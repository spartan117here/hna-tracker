import base64
import json
import logging
import re
import time
from pathlib import Path
from typing import Any, Dict, List, Optional, Protocol

from google.oauth2 import service_account
from googleapiclient.discovery import build
from googleapiclient.errors import HttpError

from app.core.config import get_settings
from app.core.exceptions import BadRequestException

logger = logging.getLogger("hna.google_sheets")

SHEETS_READONLY_SCOPES = ["https://www.googleapis.com/auth/spreadsheets.readonly"]
_SPREADSHEET_URL_REGEX = re.compile(r"/spreadsheets/d/([A-Za-z0-9\-_]+)")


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


def _extract_google_error_summary(exc: HttpError) -> tuple[str, str]:
    raw_content = getattr(exc, "content", None)
    if raw_content:
        try:
            text = raw_content.decode("utf-8", errors="replace") if isinstance(raw_content, bytes) else str(raw_content)
            parsed = json.loads(text)
            err_obj = parsed.get("error", {}) if isinstance(parsed, dict) else {}
            return str(err_obj.get("status", "")), str(err_obj.get("message", "")).strip()
        except Exception:
            pass
    return "", str(getattr(exc, "_get_reason", lambda: "")() or "").strip()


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
    """Thread-safe Google Sheets API v4 reader using Service Account credentials and retry backoff."""

    def __init__(self, max_retries: int = 3) -> None:
        self.max_retries = max_retries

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

    def _build_service(self):
        info, _ = _parse_service_account_info()
        if not info:
            raise BadRequestException(
                "Google Service Account credentials are not configured. "
                "Set GOOGLE_SERVICE_ACCOUNT_JSON or GOOGLE_SERVICE_ACCOUNT_FILE and share the spreadsheet with the service account."
            )
        creds = service_account.Credentials.from_service_account_info(info, scopes=SHEETS_READONLY_SCOPES)
        return build("sheets", "v4", credentials=creds, cache_discovery=False)

    def _execute_with_retry(self, fn, *, context: str = "sheets_api", target: str = ""):
        last_exc: Optional[Exception] = None
        for attempt in range(self.max_retries):
            try:
                return fn()
            except HttpError as exc:
                status_code = getattr(exc.resp, "status", None)
                if status_code in {429, 500, 502, 503, 504} and attempt < self.max_retries - 1:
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
        service = self._build_service()

        def _call():
            return (
                service.spreadsheets()
                .get(spreadsheetId=sid, fields="spreadsheetId,properties/title,sheets(properties(sheetId,title,gridProperties))")
                .execute()
            )

        meta = self._execute_with_retry(_call, context="spreadsheet_metadata", target=sid)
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
        service = self._build_service()

        def _call():
            return (
                service.spreadsheets()
                .values()
                .get(spreadsheetId=sid, range=target_range, valueRenderOption="UNFORMATTED_VALUE")
                .execute()
            )

        resp = self._execute_with_retry(_call, context="worksheet_range", target=target_range)
        return resp.get("values", [])

    def get_sheet_snapshot(
        self,
        spreadsheet_id: str,
        worksheet_name: str,
        value_range: Optional[str] = None,
    ) -> Dict[str, Any]:
        """Fetch full used-range worksheet values: UNFORMATTED_VALUE, FORMATTED_VALUE, and FORMULA."""
        sid = extract_spreadsheet_id(spreadsheet_id)
        ws = (worksheet_name or "").strip()
        if not ws:
            raise BadRequestException("worksheet_name is required")
        escaped_ws = ws.replace("'", "''")
        target_range = f"'{escaped_ws}'!{value_range}" if value_range else f"'{escaped_ws}'"
        service = self._build_service()

        meta = self.get_spreadsheet_metadata(sid)
        spreadsheet_title = meta.get("title")

        def _fetch_render(render_option: str) -> Dict[str, Any]:
            def _call():
                return (
                    service.spreadsheets()
                    .values()
                    .get(spreadsheetId=sid, range=target_range, valueRenderOption=render_option)
                    .execute()
                )

            return self._execute_with_retry(
                _call,
                context=f"worksheet_snapshot_{render_option.lower()}",
                target=target_range,
            )

        unformatted_resp = _fetch_render("UNFORMATTED_VALUE")
        formatted_resp = _fetch_render("FORMATTED_VALUE")
        formula_resp = _fetch_render("FORMULA")

        return {
            "spreadsheet_id": sid,
            "spreadsheet_title": spreadsheet_title,
            "worksheet_name": ws,
            "used_range": unformatted_resp.get("range") or formatted_resp.get("range") or target_range,
            "unformatted_values": unformatted_resp.get("values", []),
            "formatted_values": formatted_resp.get("values", []),
            "formula_values": formula_resp.get("values", []),
        }


_default_sheets_client: Optional[SheetsClientProtocol] = None


def get_google_sheets_client() -> SheetsClientProtocol:
    global _default_sheets_client
    if _default_sheets_client is not None:
        return _default_sheets_client
    return GoogleSheetsClient()


def set_google_sheets_client_override(client: Optional[SheetsClientProtocol]) -> None:
    """Test hook allowing deterministic fake Google Sheets clients without network calls."""
    global _default_sheets_client
    _default_sheets_client = client
