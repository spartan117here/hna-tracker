import base64
import hashlib
import json
import logging
import re
import threading
import time
from pathlib import Path
from typing import Any, Dict, List, Optional, Protocol
from urllib.parse import quote

import google.auth.transport.requests as google_auth_requests
from google.auth.transport.requests import AuthorizedSession
from google.oauth2 import service_account
from requests.adapters import HTTPAdapter

try:
    from googleapiclient.errors import HttpError
except ImportError:  # pragma: no cover - optional fallback if googleapiclient is removed
    class HttpError(Exception):  # type: ignore[no-redef]
        pass

from app.core.config import get_settings
from app.core.exceptions import BadRequestException

logger = logging.getLogger("hna.google_sheets")

SHEETS_READONLY_SCOPES = ["https://www.googleapis.com/auth/spreadsheets.readonly"]
_SHEETS_API_BASE = "https://sheets.googleapis.com/v4/spreadsheets"
_SPREADSHEET_URL_REGEX = re.compile(r"/spreadsheets/d/([A-Za-z0-9\-_]+)")


def _col_letter(col_idx_1based: int) -> str:
    res = ""
    n = max(1, int(col_idx_1based))
    while n > 0:
        n, rem = divmod(n - 1, 26)
        res = chr(65 + rem) + res
    return res


class _SheetsApiHttpError(Exception):
    """Lightweight HTTP error container for direct Sheets REST responses."""

    def __init__(self, status_code: int, content: bytes | str = b"", reason: str = "") -> None:
        self.status_code = status_code
        self.content = content
        self.reason = reason
        super().__init__(f"Google Sheets API HTTP {status_code}: {reason}")


def extract_spreadsheet_id(raw_value: str) -> str:
    """Extract canonical Google Spreadsheet ID from either a bare ID or a full Google Sheets URL."""
    cleaned = (raw_value or "").strip().strip("'\"")
    if not cleaned:
        raise BadRequestException("spreadsheet_id is required")
    m = _SPREADSHEET_URL_REGEX.search(cleaned)
    if m:
        return m.group(1)
    if "/" in cleaned or "?" in cleaned or "#" in cleaned:
        candidate = cleaned.split("/", 1)[0].split("?", 1)[0].split("#", 1)[0].strip()
        if candidate and not candidate.startswith("http"):
            return candidate
        raise BadRequestException(
            "Invalid Google Spreadsheet URL or ID. Paste a valid Google Spreadsheet ID or docs.google.com/spreadsheets/d/... URL."
        )
    return cleaned


def _extract_google_error_summary(exc: Exception) -> tuple[str, str]:
    raw_content = getattr(exc, "content", None)
    if raw_content:
        try:
            text = raw_content.decode("utf-8", errors="replace") if isinstance(raw_content, bytes) else str(raw_content)
            parsed = json.loads(text)
            err_obj = parsed.get("error", {}) if isinstance(parsed, dict) else {}
            return str(err_obj.get("status", "")), str(err_obj.get("message", "")).strip()
        except Exception:
            pass
    reason_fn = getattr(exc, "_get_reason", None)
    reason = reason_fn() if callable(reason_fn) else getattr(exc, "reason", "")
    return "", str(reason or "").strip()


class SheetsClientProtocol(Protocol):
    """Protocol implemented by both live GoogleSheetsClient and deterministic test fakes."""

    def is_configured(self) -> bool: ...

    def get_configuration_status(self) -> Dict[str, Any]: ...

    def get_spreadsheet_metadata(self, spreadsheet_id: str) -> Dict[str, Any]: ...

    def get_sheet_values(
        self,
        spreadsheet_id: str,
        worksheet_name: str,
        value_range: Optional[str] = None,
    ) -> List[List[Any]]: ...

    def get_sheet_snapshot(
        self,
        spreadsheet_id: str,
        worksheet_name: str,
        value_range: Optional[str] = None,
    ) -> Dict[str, Any]: ...


def _normalize_sa_dict(parsed: Any) -> Optional[Dict[str, Any]]:
    if not isinstance(parsed, dict):
        return None
    if parsed.get("type") and parsed.get("type") != "service_account":
        return None
    if not parsed.get("client_email") or not parsed.get("private_key"):
        return None
    out = dict(parsed)
    pk = str(out["private_key"])
    if "\\n" in pk and "\n" not in pk:
        out["private_key"] = pk.replace("\\n", "\n")
    return out


def _decode_json_or_base64(raw_text: str) -> Optional[Dict[str, Any]]:
    cleaned = (raw_text or "").strip()
    if len(cleaned) >= 2 and cleaned[0] == cleaned[-1] and cleaned[0] in {"'", '"'}:
        cleaned = cleaned[1:-1].strip()
    if not cleaned:
        return None

    candidates: List[str] = []
    if cleaned.startswith("{"):
        candidates.append(cleaned.lstrip("\ufeff"))
    else:
        compact = "".join(cleaned.split())
        padded = compact + "=" * (-len(compact) % 4)
        for decoder in (base64.b64decode, base64.urlsafe_b64decode):
            try:
                candidates.append(decoder(padded).decode("utf-8-sig"))
            except Exception:
                continue
        candidates.append(cleaned)

    for candidate in candidates:
        try:
            parsed = json.loads(candidate)
        except Exception:
            continue
        sa = _normalize_sa_dict(parsed)
        if sa is not None:
            return sa
    return None


def _parse_service_account_info() -> tuple[Optional[Dict[str, Any]], str]:
    """Load service account JSON from GOOGLE_SERVICE_ACCOUNT_JSON (raw or base64) or file path."""
    settings = get_settings()
    raw_json = (settings.GOOGLE_SERVICE_ACCOUNT_JSON or "").strip()
    if raw_json:
        sa = _decode_json_or_base64(raw_json)
        if sa is not None:
            return sa, "env_json"
        raise BadRequestException(
            "GOOGLE_SERVICE_ACCOUNT_JSON is set but could not be parsed as a valid Google Service Account JSON."
        )

    file_path = (settings.GOOGLE_SERVICE_ACCOUNT_FILE or "").strip().strip("'\"")
    if file_path:
        path = Path(file_path)
        if not path.is_file():
            raise BadRequestException("Configured GOOGLE_SERVICE_ACCOUNT_FILE path was not found.")
        try:
            sa = _normalize_sa_dict(json.loads(path.read_text(encoding="utf-8-sig")))
            if sa is not None:
                return sa, "service_account_file"
        except Exception as exc:
            raise BadRequestException("GOOGLE_SERVICE_ACCOUNT_FILE is not valid Service Account JSON.") from exc
        raise BadRequestException("GOOGLE_SERVICE_ACCOUNT_FILE is not valid Service Account JSON.")

    return None, "unconfigured"


class GoogleSheetsClient:
    """Thread-safe Google Sheets API v4 reader using direct REST AuthorizedSession and retry backoff."""

    def __init__(self, max_retries: int = 3, request_timeout: tuple[float, float] = (10.0, 30.0)) -> None:
        self.max_retries = max_retries
        self.request_timeout = request_timeout
        self._session_lock = threading.Lock()
        self._session: Optional[AuthorizedSession] = None
        self._creds: Optional[service_account.Credentials] = None
        self._session_fingerprint: Optional[str] = None

    def close(self) -> None:
        """Close the cached AuthorizedSession cleanly."""
        with self._session_lock:
            if self._session is not None:
                try:
                    self._session.close()
                except Exception:
                    pass
                self._session = None
                self._creds = None
                self._session_fingerprint = None

    def is_configured(self) -> bool:
        try:
            info, mode = _parse_service_account_info()
            return info is not None and mode != "unconfigured"
        except BadRequestException:
            return False

    def get_configuration_status(self) -> Dict[str, Any]:
        settings = get_settings()
        try:
            info, mode = _parse_service_account_info()
            email_domain = ""
            if info and "@" in str(info.get("client_email", "")):
                email_domain = f"...@{str(info['client_email']).split('@', 1)[1]}"
            return {
                "service_account_configured": info is not None,
                "auth_source": mode,
                "service_account_hint": email_domain or None,
                "webhook_secret_configured": bool((settings.GOOGLE_SHEETS_WEBHOOK_SECRET or "").strip()),
                "sync_enabled": bool(settings.GOOGLE_SHEETS_SYNC_ENABLED),
            }
        except BadRequestException as exc:
            return {
                "service_account_configured": False,
                "auth_source": "invalid_config",
                "service_account_hint": None,
                "configuration_error": exc.detail,
                "webhook_secret_configured": bool((settings.GOOGLE_SHEETS_WEBHOOK_SECRET or "").strip()),
                "sync_enabled": bool(settings.GOOGLE_SHEETS_SYNC_ENABLED),
            }

    def _get_session(self, *, force_refresh: bool = False) -> AuthorizedSession:
        info, _ = _parse_service_account_info()
        if not info:
            raise BadRequestException(
                "Google Service Account credentials are not configured. "
                "Set GOOGLE_SERVICE_ACCOUNT_JSON or GOOGLE_SERVICE_ACCOUNT_FILE and share the spreadsheet with the service account."
            )
        fingerprint = hashlib.sha256(
            json.dumps(
                {
                    "client_email": info.get("client_email"),
                    "private_key_id": info.get("private_key_id"),
                    "private_key": info.get("private_key"),
                },
                sort_keys=True,
            ).encode("utf-8")
        ).hexdigest()

        with self._session_lock:
            if self._session is None or self._session_fingerprint != fingerprint:
                if self._session is not None:
                    try:
                        self._session.close()
                    except Exception:
                        pass
                creds = service_account.Credentials.from_service_account_info(info, scopes=SHEETS_READONLY_SCOPES)
                session = AuthorizedSession(creds)
                adapter = HTTPAdapter(pool_connections=4, pool_maxsize=8)
                session.mount("https://", adapter)
                self._creds = creds
                self._session = session
                self._session_fingerprint = fingerprint
            elif force_refresh and self._creds is not None:
                self._creds.refresh(google_auth_requests.Request())
            elif self._creds is not None and not self._creds.valid:
                self._creds.refresh(google_auth_requests.Request())
            return self._session

    def _request_json(
        self,
        path: str,
        *,
        params: Optional[Dict[str, str]] = None,
        context: str = "sheets_api",
        target: str = "",
    ) -> Dict[str, Any]:
        url = f"{_SHEETS_API_BASE}/{path}"
        refreshed_once = False

        def _call() -> Dict[str, Any]:
            nonlocal refreshed_once
            session = self._get_session(force_refresh=refreshed_once)
            resp = session.get(url, params=params, timeout=self.request_timeout)
            if resp.status_code == 401 and not refreshed_once:
                refreshed_once = True
                raise _SheetsApiHttpError(401, resp.content, resp.reason or "Unauthorized")
            if resp.status_code >= 400:
                raise _SheetsApiHttpError(resp.status_code, resp.content, resp.reason or "")
            return resp.json()

        return self._execute_with_retry(_call, context=context, target=target)

    def _execute_with_retry(self, fn, *, context: str = "sheets_api", target: str = ""):
        last_exc: Optional[Exception] = None
        for attempt in range(self.max_retries):
            try:
                return fn()
            except (_SheetsApiHttpError, HttpError) as exc:
                status_code = getattr(exc, "status_code", None)
                if status_code is None:
                    status_code = getattr(getattr(exc, "resp", None), "status", None)
                if status_code in {401, 429, 500, 502, 503, 504} and attempt < self.max_retries - 1:
                    time.sleep(0.5 * (2**attempt))
                    last_exc = exc
                    continue
                err_status, google_msg = _extract_google_error_summary(exc)
                suffix = f" (Google API {status_code}: {google_msg})" if google_msg else ""
                if status_code == 400:
                    if "not supported for this document" in google_msg.lower():
                        raise BadRequestException(
                            "This Google Drive file appears to be an uploaded Excel (.xlsx) workbook rather than a native Google Sheet. "
                            "Open it in Google Sheets and use File -> Save as Google Sheets, then inspect the new Spreadsheet ID."
                        ) from exc
                    raise BadRequestException(
                        f"Google Sheets API rejected request for {target or 'spreadsheet'}{suffix}."
                    ) from exc
                if status_code == 403:
                    if "has not been used" in google_msg.lower() or "disabled" in google_msg.lower():
                        raise BadRequestException(
                            f"Google Sheets API is not enabled on the Service Account GCP project{suffix}."
                        ) from exc
                    raise BadRequestException(
                        f"Access denied reading Google Spreadsheet. Share the sheet as Viewer with the configured Google Service Account{suffix}."
                    ) from exc
                if status_code == 404:
                    if context == "spreadsheet_metadata":
                        raise BadRequestException(
                            f"Google Spreadsheet '{target}' was not found or is not shared with the configured Service Account. "
                            "Verify the Spreadsheet ID, ensure the sheet is shared as Viewer with the Service Account email, "
                            f"and convert uploaded .xlsx files via File -> Save as Google Sheets.{suffix}"
                        ) from exc
                    raise BadRequestException(
                        f"Worksheet tab or range {target} was not found in the Google Spreadsheet{suffix}."
                    ) from exc
                raise BadRequestException(f"Google Sheets API error (HTTP {status_code or 'unknown'}){suffix}.") from exc
            except BadRequestException:
                raise
            except Exception as exc:
                last_exc = exc
                if attempt < self.max_retries - 1:
                    time.sleep(0.5 * (2**attempt))
                    continue
                raise BadRequestException("Unable to communicate with Google Sheets API.") from exc
        if last_exc:
            raise BadRequestException("Google Sheets API retry limit exceeded.") from last_exc

    def get_spreadsheet_metadata(self, spreadsheet_id: str) -> Dict[str, Any]:
        sid = extract_spreadsheet_id(spreadsheet_id)
        meta = self._request_json(
            quote(sid, safe=""),
            params={"fields": "spreadsheetId,properties/title,sheets(properties(sheetId,title,gridProperties))"},
            context="spreadsheet_metadata",
            target=sid,
        )
        sheets = []
        for s in meta.get("sheets", []):
            props = s.get("properties", {})
            grid = props.get("gridProperties", {})
            sheets.append({
                "sheet_id": props.get("sheetId"),
                "title": props.get("title", ""),
                "row_count": grid.get("rowCount", 0),
                "column_count": grid.get("columnCount", 0),
            })
        return {
            "spreadsheet_id": meta.get("spreadsheetId", sid),
            "title": meta.get("properties", {}).get("title", ""),
            "worksheets": sheets,
        }

    def get_sheet_values(
        self,
        spreadsheet_id: str,
        worksheet_name: str,
        value_range: Optional[str] = None,
    ) -> List[List[Any]]:
        sid = extract_spreadsheet_id(spreadsheet_id)
        ws = (worksheet_name or "").strip()
        if not ws:
            raise BadRequestException("worksheet_name is required")
        escaped_ws = ws.replace("'", "''")
        target_range = f"'{escaped_ws}'!{value_range}" if value_range else f"'{escaped_ws}'"
        resp = self._request_json(
            f"{quote(sid, safe='')}/values/{quote(target_range, safe='')}",
            params={"valueRenderOption": "UNFORMATTED_VALUE", "fields": "range,values"},
            context="worksheet_range",
            target=target_range,
        )
        return resp.get("values", [])

    def _extract_row_dropdown_validations(
        self,
        spreadsheet_id: str,
        worksheet_name: str,
        *,
        sample_start_row: int = 24,
        sample_end_row: int = 28,
        max_cols: int = 26,
    ) -> Dict[str, List[str]]:
        """Read Google Sheets data validation dropdown options (ONE_OF_LIST / ONE_OF_RANGE) safely."""
        escaped_ws = worksheet_name.replace("'", "''")
        end_col = _col_letter(max(1, min(max_cols, 52)))
        sample_range = f"'{escaped_ws}'!A{sample_start_row}:{end_col}{sample_end_row}"
        try:
            resp = self._request_json(
                quote(spreadsheet_id, safe=""),
                params={
                    "ranges": sample_range,
                    "includeGridData": "true",
                    "fields": "sheets(data(rowData(values(dataValidation(condition(type,values(userEnteredValue)))))))",
                },
                context="worksheet_validations",
                target=sample_range,
            )
        except Exception as exc:
            logger.debug("Optional sheet data-validation lookup skipped for %s: %s", sample_range, exc)
            return {}

        validations_by_col: Dict[str, List[str]] = {}
        range_cache: Dict[str, List[str]] = {}
        for sheet in resp.get("sheets", []) or []:
            for grid in sheet.get("data", []) or []:
                for row_data in grid.get("rowData", []) or []:
                    for idx0, cell_meta in enumerate(row_data.get("values", []) or []):
                        col_ltr = _col_letter(idx0 + 1)
                        if col_ltr in validations_by_col:
                            continue
                        dv = (cell_meta or {}).get("dataValidation") or {}
                        cond = dv.get("condition") or {}
                        cond_type = cond.get("type")
                        raw_vals = cond.get("values") or []
                        options: List[str] = []
                        if cond_type == "ONE_OF_LIST":
                            for item in raw_vals:
                                txt = str((item or {}).get("userEnteredValue") or "").strip()
                                if txt and txt not in options:
                                    options.append(txt)
                        elif cond_type == "ONE_OF_RANGE" and raw_vals:
                            ref = str((raw_vals[0] or {}).get("userEnteredValue") or "").lstrip("=").strip()
                            if ref:
                                if ref not in range_cache:
                                    try:
                                        if "!" in ref:
                                            ref_ws, ref_rng = ref.split("!", 1)
                                            ref_ws = ref_ws.strip().strip("'")
                                        else:
                                            ref_ws, ref_rng = worksheet_name, ref
                                        vals = self.get_sheet_values(spreadsheet_id, ref_ws, ref_rng)
                                        collected: List[str] = []
                                        for row_vals in vals:
                                            for v in row_vals:
                                                txt = str(v).strip() if v is not None else ""
                                                if txt and txt not in collected:
                                                    collected.append(txt)
                                        range_cache[ref] = collected
                                    except Exception:
                                        range_cache[ref] = []
                                options = list(range_cache[ref])
                        if options:
                            validations_by_col[col_ltr] = options
        return validations_by_col

    def get_worksheet_validations(
        self,
        spreadsheet_id: str,
        worksheet_name: str,
        *,
        sample_start_row: int = 24,
        sample_end_row: int = 28,
        max_cols: int = 26,
    ) -> Dict[str, List[str]]:
        """Public helper to fetch Google Sheets dropdown validation options without bloating get_sheet_snapshot."""
        sid = extract_spreadsheet_id(spreadsheet_id)
        ws = (worksheet_name or "").strip()
        if not ws:
            return {}
        return self._extract_row_dropdown_validations(
            sid,
            ws,
            sample_start_row=sample_start_row,
            sample_end_row=sample_end_row,
            max_cols=max_cols,
        )

    def get_sheet_snapshot(
        self,
        spreadsheet_id: str,
        worksheet_name: str,
        value_range: Optional[str] = None,
    ) -> Dict[str, Any]:
        """Fetch bounded worksheet values: UNFORMATTED_VALUE, FORMATTED_VALUE, and FORMULA."""
        sid = extract_spreadsheet_id(spreadsheet_id)
        ws = (worksheet_name or "").strip()
        if not ws:
            raise BadRequestException("worksheet_name is required")
        escaped_ws = ws.replace("'", "''")
        target_range = f"'{escaped_ws}'!{value_range}" if value_range else f"'{escaped_ws}'"

        meta = self.get_spreadsheet_metadata(sid)
        spreadsheet_title = meta.get("title")
        encoded_sid = quote(sid, safe="")

        def _fetch_render(render_option: str, fetch_range: str) -> Dict[str, Any]:
            return self._request_json(
                f"{encoded_sid}/values/{quote(fetch_range, safe='')}",
                params={"valueRenderOption": render_option, "fields": "range,values"},
                context=f"worksheet_snapshot_{render_option.lower()}",
                target=fetch_range,
            )

        unformatted_resp = _fetch_render("UNFORMATTED_VALUE", target_range)
        u_values = unformatted_resp.get("values", [])

        # Tighten secondary render ranges around populated rows/cols to avoid scanning giant blank grids
        render_range = target_range
        if value_range is None:
            ws_meta = next(
                (w for w in meta.get("worksheets", []) if (w.get("title") or "").strip().lower() == ws.lower()),
                None,
            )
            grid_rows = int((ws_meta or {}).get("row_count") or 0)
            grid_cols = int((ws_meta or {}).get("column_count") or 0)
            u_rows = len(u_values)
            u_cols = max((len(r) for r in u_values), default=0)
            if u_rows > 0 and u_cols > 0:
                bound_rows = max(u_rows + 25, 30)
                bound_cols = max(u_cols + 4, 26)
            else:
                bound_rows = 50
                bound_cols = 26
            if grid_rows > 0:
                bound_rows = min(grid_rows, bound_rows)
            if grid_cols > 0:
                bound_cols = min(grid_cols, bound_cols)
            render_range = f"'{escaped_ws}'!A1:{_col_letter(bound_cols)}{bound_rows}"

        formatted_resp = _fetch_render("FORMATTED_VALUE", render_range)
        formula_resp = _fetch_render("FORMULA", render_range)

        return {
            "spreadsheet_id": sid,
            "spreadsheet_title": spreadsheet_title,
            "worksheet_name": ws,
            "used_range": unformatted_resp.get("range") or formatted_resp.get("range") or target_range,
            "unformatted_values": u_values,
            "formatted_values": formatted_resp.get("values", []),
            "formula_values": formula_resp.get("values", []),
        }


_default_sheets_client: Optional[SheetsClientProtocol] = None
_singleton_live_client: Optional[GoogleSheetsClient] = None
_client_singleton_lock = threading.Lock()


def get_google_sheets_client() -> SheetsClientProtocol:
    global _default_sheets_client, _singleton_live_client
    if _default_sheets_client is not None:
        return _default_sheets_client
    with _client_singleton_lock:
        if _singleton_live_client is None:
            _singleton_live_client = GoogleSheetsClient()
        return _singleton_live_client


def set_google_sheets_client_override(client: Optional[SheetsClientProtocol]) -> None:
    """Test hook allowing deterministic fake Google Sheets clients without network calls."""
    global _default_sheets_client
    _default_sheets_client = client
