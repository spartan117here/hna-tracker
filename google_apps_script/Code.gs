/**
 * Pothys Swarna Mahal HNA Tracker — Google Apps Script Real-Time Sync Bridge
 *
 * Target Spreadsheet ID : 1X11t4N_eX6DNosv3LIugFzVMtlQzK5GrUQsFxMJt6VM
 * Target Worksheet      : Guest Tracker
 * Header Row / Data Row : 23 / 24+
 *
 * SETUP:
 * 1. Open Extensions -> Apps Script inside your Google Spreadsheet.
 * 2. Paste this entire file into Code.gs and save.
 * 3. Open Project Settings -> Script Properties and configure:
 *    - HNA_BACKEND_BASE_URL = https://hna-tracker.onrender.com/api/v1
 *    - HNA_WEBHOOK_SECRET   = <exact GOOGLE_SHEETS_WEBHOOK_SECRET configured on Render>
 *    - HNA_HEADER_ROWS_JSON = {"Guest Tracker": 23}
 * 4. Select HNA_SETUP_TRIGGERS from the toolbar and click Run once (grant permissions).
 *
 * INSTALLED TRIGGERS (idempotent — safe to re-run HNA_SETUP_TRIGGERS):
 * - onInstallableEdit      : Batched row edits, multi-row pastes, and cleared-row detection on Guest Tracker
 * - onInstallableChange    : Structural row inserts, deletions, and sheet changes targeted at Guest Tracker
 * - HNA_SCHEDULED_RECONCILE: 5-minute scheduled reconciliation & Render wake-up safety net
 */

const DEFAULT_BACKEND_BASE_URL = "https://hna-tracker.onrender.com/api/v1";
const DEFAULT_HEADER_ROWS_JSON = '{"Guest Tracker": 23}';
const TARGET_SPREADSHEET_ID = "1X11t4N_eX6DNosv3LIugFzVMtlQzK5GrUQsFxMJt6VM";
const TARGET_WORKSHEET_NAME = "Guest Tracker";

function onOpen() {
  SpreadsheetApp.getUi()
    .createMenu("HNA Tracker Sync")
    .addItem("Install Real-Time & Safety Triggers", "HNA_SETUP_TRIGGERS")
    .addItem("Trigger Safety Reconciliation Now", "HNA_SCHEDULED_RECONCILE")
    .addToUi();
}

function HNA_SETUP_TRIGGERS() {
  const ss = SpreadsheetApp.getActive();
  const triggers = ScriptApp.getProjectTriggers();
  const managed = new Set([
    "onInstallableEdit",
    "onInstallableChange",
    "HNA_SCHEDULED_RECONCILE",
  ]);

  for (const t of triggers) {
    if (managed.has(t.getHandlerFunction())) {
      ScriptApp.deleteTrigger(t);
    }
  }

  ScriptApp.newTrigger("onInstallableEdit").forSpreadsheet(ss).onEdit().create();
  ScriptApp.newTrigger("onInstallableChange").forSpreadsheet(ss).onChange().create();
  ScriptApp.newTrigger("HNA_SCHEDULED_RECONCILE").timeBased().everyMinutes(5).create();
}

function _getConfig() {
  const props = PropertiesService.getScriptProperties();
  const rawBaseUrl = props.getProperty("HNA_BACKEND_BASE_URL") || DEFAULT_BACKEND_BASE_URL;
  const baseUrl = rawBaseUrl.trim().replace(/\/+$/, "");
  const secret = (props.getProperty("HNA_WEBHOOK_SECRET") || "").trim();

  let headerRows = { "Guest Tracker": 23 };
  try {
    const rawMap = props.getProperty("HNA_HEADER_ROWS_JSON") || DEFAULT_HEADER_ROWS_JSON;
    const parsed = JSON.parse(rawMap);
    if (parsed && typeof parsed === "object") {
      headerRows = parsed;
    }
  } catch (_err) {
    headerRows = { "Guest Tracker": 23 };
  }

  if (!secret) {
    throw new Error(
      "Missing Script Property HNA_WEBHOOK_SECRET. Add it in Project Settings -> Script Properties."
    );
  }

  return { baseUrl, secret, headerRows };
}

function _colLetter(colIndex) {
  let res = "";
  let n = colIndex;
  while (n > 0) {
    const rem = (n - 1) % 26;
    n = Math.floor((n - 1) / 26);
    res = String.fromCharCode(65 + rem) + res;
  }
  return res;
}

function _resolveHeaderRow(sheet, sheetName, headerRowsMap) {
  if (headerRowsMap && typeof headerRowsMap[sheetName] === "number" && headerRowsMap[sheetName] >= 1) {
    return headerRowsMap[sheetName];
  }
  if (sheet.getLastRow() >= 23) {
    const maxCols = Math.min(sheet.getLastColumn() || 15, 15);
    const r23 = sheet.getRange(23, 1, 1, maxCols).getValues()[0];
    const joined = r23.map((v) => String(v || "").toLowerCase()).join("|");
    if (joined.includes("cust id") || joined.includes("customers name")) {
      return 23;
    }
  }
  return sheetName === TARGET_WORKSHEET_NAME ? 23 : 1;
}

function _hmacHex(secret, body) {
  const sigBytes = Utilities.computeHmacSha256Signature(body, secret, Utilities.Charset.UTF_8);
  return sigBytes.map((b) => ("0" + (b & 0xff).toString(16)).slice(-2)).join("");
}

function _hashString(text) {
  const digest = Utilities.computeDigest(Utilities.DigestAlgorithm.SHA_256, text, Utilities.Charset.UTF_8);
  return digest
    .map((b) => ("0" + (b & 0xff).toString(16)).slice(-2))
    .join("")
    .slice(0, 48);
}

function _buildDeliveryId(tag) {
  return _hashString(tag + "|" + Date.now() + "|" + Utilities.getUuid());
}

function _postToBackend(url, secret, payload) {
  const body = JSON.stringify(payload);
  const signature = "sha256=" + _hmacHex(secret, body);
  const options = {
    method: "post",
    contentType: "application/json",
    muteHttpExceptions: true,
    payload: body,
    headers: {
      "X-HNA-Webhook-Secret": secret,
      "X-HNA-Webhook-Signature": signature,
    },
  };

  let resp = null;
  let code = 0;
  try {
    resp = UrlFetchApp.fetch(url, options);
    code = resp.getResponseCode();
  } catch (err) {
    console.warn("HNA sync initial request error (" + err + "); retrying once after wake-up delay.");
    code = 503;
  }

  // Retry once after cold-start / transient error (e.g. Render free-tier wake-up)
  if (code === 429 || code === 502 || code === 503 || code === 504) {
    Utilities.sleep(8000);
    resp = UrlFetchApp.fetch(url, options);
    code = resp.getResponseCode();
  }

  const respText = resp ? resp.getContentText() : "";
  if (code < 200 || code >= 300) {
    console.error("HNA sync webhook error HTTP " + code + ": " + respText);
  }
  return { code: code, body: respText };
}

function onInstallableEdit(e) {
  if (!e || !e.range) return;

  const range = e.range;
  const sheet = range.getSheet();
  const sheetName = sheet.getName();
  if (sheetName !== TARGET_WORKSHEET_NAME) return;

  const lock = LockService.getScriptLock();
  if (!lock.tryLock(15000)) return;

  try {
    const cfg = _getConfig();
    const ssId = sheet.getParent().getId() || TARGET_SPREADSHEET_ID;

    const headerRow = _resolveHeaderRow(sheet, sheetName, cfg.headerRows);
    const dataStartRow = headerRow + 1;
    const rawRowStart = range.getRow();
    const rowEnd = range.getLastRow();
    const editedRangeA1 = range.getA1Notation();

    // Edits in Section A (rows 1..headerRow-1), headers (row 23), or overlapping ranges trigger
    // a full-worksheet snapshot webhook so summary cells, targets, formulas & cleared cells sync.
    if (rawRowStart < dataStartRow) {
      _postToBackend(cfg.baseUrl + "/sheets-sync/webhook", cfg.secret, {
        spreadsheet_id: ssId,
        worksheet_name: TARGET_WORKSHEET_NAME,
        trigger_type: "sheet_edit",
        delivery_id: _buildDeliveryId(ssId + "|" + TARGET_WORKSHEET_NAME + "|sheet|" + editedRangeA1),
        edited_range: editedRangeA1,
        edited_rows: [],
        reconcile_recommended: true,
      });
      return;
    }

    const rowStart = rawRowStart;
    const lastCol = sheet.getLastColumn();
    if (lastCol <= 0) return;

    const headers = sheet.getRange(headerRow, 1, 1, lastCol).getValues()[0];
    const rowCount = rowEnd - rowStart + 1;
    const grid = sheet.getRange(rowStart, 1, rowCount, lastCol).getValues();
    const tz = Session.getScriptTimeZone();

    const editedRows = [];
    let hasBlankRow = false;

    for (let i = 0; i < grid.length; i++) {
      const rowNum = rowStart + i;
      const values = {};
      let hasNonEmpty = false;

      for (let c = 0; c < headers.length; c++) {
        const hdr = String(headers[c] || "").trim();
        if (!hdr) continue;
        const cellVal = grid[i][c];
        if (cellVal !== "" && cellVal !== null && cellVal !== undefined) {
          hasNonEmpty = true;
        }
        values[_colLetter(c + 1) + "::" + hdr] =
          cellVal instanceof Date ? Utilities.formatDate(cellVal, tz, "yyyy-MM-dd") : cellVal;
      }

      if (hasNonEmpty) {
        editedRows.push({ row_number: rowNum, values: values });
      } else {
        hasBlankRow = true;
      }
    }

    const triggerType = rowCount > 1 ? "paste" : "edit";
    if (editedRows.length === 0) {
      // Single-row or multi-row clear -> trigger safe backend reconciliation (soft-deactivates removed rows)
      _postToBackend(cfg.baseUrl + "/sheets-sync/webhook", cfg.secret, {
        spreadsheet_id: ssId,
        worksheet_name: TARGET_WORKSHEET_NAME,
        trigger_type: "remove_row",
        delivery_id: _buildDeliveryId(ssId + "|" + TARGET_WORKSHEET_NAME + "|rm|" + rowStart + "-" + rowEnd),
        edited_range: editedRangeA1,
        edited_rows: [],
        reconcile_recommended: true,
      });
      return;
    }

    // Send edited/pasted rows in 200-row chunks without per-cell HTTP flooding
    const BATCH_SIZE = 200;
    for (let offset = 0; offset < editedRows.length; offset += BATCH_SIZE) {
      const chunk = editedRows.slice(offset, offset + BATCH_SIZE);
      const deliveryId = _buildDeliveryId(
        ssId + "|" + TARGET_WORKSHEET_NAME + "|" + triggerType + "|" + offset + "|" + chunk.length
      );
      _postToBackend(cfg.baseUrl + "/sheets-sync/webhook", cfg.secret, {
        spreadsheet_id: ssId,
        worksheet_name: TARGET_WORKSHEET_NAME,
        trigger_type: triggerType,
        delivery_id: deliveryId,
        edited_range: editedRangeA1,
        edited_rows: chunk,
        reconcile_recommended: offset + BATCH_SIZE >= editedRows.length,
      });
    }

    // If a paste both updated some rows and cleared others in the same range, run missing-row diff immediately
    if (hasBlankRow) {
      _postToBackend(cfg.baseUrl + "/sheets-sync/webhook", cfg.secret, {
        spreadsheet_id: ssId,
        worksheet_name: TARGET_WORKSHEET_NAME,
        trigger_type: "remove_row",
        delivery_id: _buildDeliveryId(
          ssId + "|" + TARGET_WORKSHEET_NAME + "|mixed-rm|" + rowStart + "-" + rowEnd
        ),
        edited_range: editedRangeA1,
        edited_rows: [],
        reconcile_recommended: true,
      });
    }
  } finally {
    lock.releaseLock();
  }
}

function onInstallableChange(e) {
  if (!e) return;
  const changeType = String(e.changeType || "").toUpperCase();
  if (
    changeType === "REMOVE_ROW" ||
    changeType === "OTHER" ||
    changeType === "INSERT_ROW" ||
    changeType === "INSERT_COLUMN" ||
    changeType === "REMOVE_COLUMN"
  ) {
    const ss = e.source || SpreadsheetApp.getActive();
    const targetSheet = ss.getSheetByName(TARGET_WORKSHEET_NAME);
    if (!targetSheet) return;

    const lock = LockService.getScriptLock();
    if (!lock.tryLock(15000)) return;
    try {
      const cfg = _getConfig();
      const ssId = ss.getId() || TARGET_SPREADSHEET_ID;
      _postToBackend(cfg.baseUrl + "/sheets-sync/webhook", cfg.secret, {
        spreadsheet_id: ssId,
        worksheet_name: TARGET_WORKSHEET_NAME,
        trigger_type: changeType === "REMOVE_ROW" ? "remove_row" : "change",
        delivery_id: _buildDeliveryId(ssId + "|" + TARGET_WORKSHEET_NAME + "|" + changeType),
        edited_rows: [],
        reconcile_recommended: true,
      });
    } finally {
      lock.releaseLock();
    }
  }
}

function HNA_SCHEDULED_RECONCILE() {
  const cfg = _getConfig();
  _postToBackend(cfg.baseUrl + "/sheets-sync/reconcile-scheduled", cfg.secret, {
    triggered_at: new Date().toISOString(),
  });
}
