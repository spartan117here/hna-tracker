/**
 * Pothys Swarna Mahal HNA Tracker — Google Apps Script Real-Time Sync Bridge
 *
 * Target Spreadsheet ID : 1X11t4N_eX6DNosv3LIugFzVMtlQzK5GrUQsFxMJt6VM
 * Target Worksheet      : Guest Tracker
 * Section A             : Rows 1–22 (Headers Row 6, Sources Rows 7–19, Total Row 20)
 * Section B             : Row 23 Headers, Row 24+ Customer Records
 *
 * MANUAL INSTALLATION / UPDATE STEPS:
 * 1. Open Google Sheets -> Extensions -> Apps Script.
 * 2. Replace everything in Code.gs with this entire file and click Save (Ctrl+S).
 * 3. Open Project Settings -> Script Properties and verify:
 *    - HNA_BACKEND_BASE_URL = https://hna-tracker.onrender.com/api/v1
 *    - HNA_WEBHOOK_SECRET   = <exact GOOGLE_SHEETS_WEBHOOK_SECRET configured on Render>
 *    - HNA_HEADER_ROWS_JSON = {"Guest Tracker": 23}
 * 4. Select HNA_SETUP_TRIGGERS from the toolbar and click Run (authorize when prompted).
 *
 * INSTALLED TRIGGERS (idempotent — safe to re-run HNA_SETUP_TRIGGERS):
 * - onInstallableEdit      : Instant sync for Section A, Header Row 23, and Section B edits/pastes/clears
 * - onInstallableChange    : Structural row/column inserts, deletions, and sheet changes on Guest Tracker
 * - HNA_SCHEDULED_RECONCILE: 5-minute safety-net reconciliation & Render wake-up
 */

const DEFAULT_BACKEND_BASE_URL = "https://hna-tracker.onrender.com/api/v1";
const DEFAULT_HEADER_ROWS_JSON = '{"Guest Tracker": 23}';
const TARGET_SPREADSHEET_ID = "1X11t4N_eX6DNosv3LIugFzVMtlQzK5GrUQsFxMJt6VM";
const TARGET_WORKSHEET_NAME = "Guest Tracker";
const WEBHOOK_RETRY_DELAYS_MS = [10000, 20000];
const RETRYABLE_HTTP_CODES = { 408: true, 429: true, 502: true, 503: true, 504: true };

function onOpen() {
  SpreadsheetApp.getUi()
    .createMenu("HNA Tracker Sync")
    .addItem("Install Real-Time & Safety Triggers", "HNA_SETUP_TRIGGERS")
    .addItem("Test Live Webhook Now", "HNA_TEST_WEBHOOK_NOW")
    .addItem("Trigger Safety Reconciliation Now", "HNA_SCHEDULED_RECONCILE")
    .addToUi();
}

function HNA_SETUP_TRIGGERS() {
  const ss = SpreadsheetApp.getActive();
  const triggers = ScriptApp.getProjectTriggers();
  const managed = {
    onInstallableEdit: true,
    onInstallableChange: true,
    HNA_SCHEDULED_RECONCILE: true,
  };

  for (let i = 0; i < triggers.length; i++) {
    const fn = triggers[i].getHandlerFunction();
    if (managed[fn]) {
      ScriptApp.deleteTrigger(triggers[i]);
    }
  }

  ScriptApp.newTrigger("onInstallableEdit").forSpreadsheet(ss).onEdit().create();
  ScriptApp.newTrigger("onInstallableChange").forSpreadsheet(ss).onChange().create();
  ScriptApp.newTrigger("HNA_SCHEDULED_RECONCILE").timeBased().everyMinutes(5).create();
  console.log("HNA Triggers installed successfully: onInstallableEdit, onInstallableChange, HNA_SCHEDULED_RECONCILE");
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

  return { baseUrl: baseUrl, secret: secret, headerRows: headerRows };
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
    const joined = r23.map(function (v) { return String(v || "").toLowerCase(); }).join("|");
    if (joined.indexOf("cust id") !== -1 || joined.indexOf("customers name") !== -1) {
      return 23;
    }
  }
  return sheetName === TARGET_WORKSHEET_NAME ? 23 : 1;
}

function _hmacHex(secret, body) {
  const sigBytes = Utilities.computeHmacSha256Signature(body, secret, Utilities.Charset.UTF_8);
  return sigBytes
    .map(function (b) { return ("0" + (b & 0xff).toString(16)).slice(-2); })
    .join("");
}

function _hashString(text) {
  const digest = Utilities.computeDigest(Utilities.DigestAlgorithm.SHA_256, text, Utilities.Charset.UTF_8);
  return digest
    .map(function (b) { return ("0" + (b & 0xff).toString(16)).slice(-2); })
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
  let lastError = "";
  const maxAttempts = 1 + WEBHOOK_RETRY_DELAYS_MS.length;

  for (let attempt = 0; attempt < maxAttempts; attempt++) {
    try {
      resp = UrlFetchApp.fetch(url, options);
      code = resp.getResponseCode();
      lastError = "";
    } catch (err) {
      code = 503;
      lastError = String(err || "Network error");
      console.warn(
        "HNA sync attempt " + (attempt + 1) + "/" + maxAttempts + " transient error: " + lastError
      );
    }

    if (code >= 200 && code < 300) {
      const okBody = resp ? resp.getContentText() : "";
      console.log(
        "HNA sync succeeded HTTP " + code + " trigger=" + (payload.trigger_type || "reconcile")
      );
      return { ok: true, code: code, body: okBody };
    }

    const shouldRetry = Boolean(RETRYABLE_HTTP_CODES[code]) && attempt < WEBHOOK_RETRY_DELAYS_MS.length;
    if (!shouldRetry) {
      break;
    }

    const delayMs = WEBHOOK_RETRY_DELAYS_MS[attempt];
    console.warn(
      "HNA sync retrying in " + delayMs + "ms after HTTP " + code + " (cold-start/transient)."
    );
    Utilities.sleep(delayMs);
  }

  const respText = resp ? resp.getContentText() : lastError;
  console.error("HNA sync webhook error HTTP " + code + ": " + respText);
  return { ok: false, code: code, body: respText };
}

function onInstallableEdit(e) {
  if (!e || !e.range) return;

  const range = e.range;
  const sheet = range.getSheet();
  const sheetName = sheet.getName();
  if (sheetName !== TARGET_WORKSHEET_NAME) return;

  const cfg = _getConfig();
  const ssId = sheet.getParent().getId() || TARGET_SPREADSHEET_ID;
  const rawRowStart = range.getRow();
  const rowEnd = range.getLastRow();
  const editedRangeA1 = range.getA1Notation();

  let headerRow = 23;
  let dataStartRow = 24;
  let snapshotPayloads = [];

  // Hold LockService briefly ONLY while reading consistent sheet state; release before network retries
  const lock = LockService.getScriptLock();
  if (!lock.tryLock(10000)) {
    console.warn("HNA onInstallableEdit lock busy; triggering fallback snapshot sync for " + editedRangeA1);
    _postToBackend(cfg.baseUrl + "/sheets-sync/webhook", cfg.secret, {
      spreadsheet_id: ssId,
      worksheet_name: TARGET_WORKSHEET_NAME,
      trigger_type: "sheet_edit",
      delivery_id: _buildDeliveryId(ssId + "|" + TARGET_WORKSHEET_NAME + "|lock|" + editedRangeA1),
      edited_range: editedRangeA1,
      edited_rows: [],
      reconcile_recommended: true,
    });
    return;
  }

  try {
    headerRow = _resolveHeaderRow(sheet, sheetName, cfg.headerRows);
    dataStartRow = headerRow + 1;

    // 1. Edits strictly in Section A (rows 1..22), Row 23 headers, or spanning across Section A & B
    if (rawRowStart < dataStartRow) {
      let triggerType = "sheet_edit";
      if (rowEnd < headerRow) {
        triggerType = "section_a_edit";
      } else if (rowEnd === headerRow) {
        triggerType = "header_edit";
      }
      snapshotPayloads.push({
        spreadsheet_id: ssId,
        worksheet_name: TARGET_WORKSHEET_NAME,
        trigger_type: triggerType,
        delivery_id: _buildDeliveryId(ssId + "|" + TARGET_WORKSHEET_NAME + "|" + triggerType + "|" + editedRangeA1),
        edited_range: editedRangeA1,
        edited_rows: [],
        reconcile_recommended: true,
      });
    } else {
      // 2. Section B edits / multi-row pastes / clears (Row 24+)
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
          // Preserve literal 0 and boolean false while distinguishing blank cells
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

      const secBTrigger = rowCount > 1 ? "paste" : "edit";
      if (editedRows.length === 0) {
        snapshotPayloads.push({
          spreadsheet_id: ssId,
          worksheet_name: TARGET_WORKSHEET_NAME,
          trigger_type: "remove_row",
          delivery_id: _buildDeliveryId(ssId + "|" + TARGET_WORKSHEET_NAME + "|rm|" + rowStart + "-" + rowEnd),
          edited_range: editedRangeA1,
          edited_rows: [],
          reconcile_recommended: true,
        });
      } else {
        const BATCH_SIZE = 200;
        for (let offset = 0; offset < editedRows.length; offset += BATCH_SIZE) {
          const chunk = editedRows.slice(offset, offset + BATCH_SIZE);
          snapshotPayloads.push({
            spreadsheet_id: ssId,
            worksheet_name: TARGET_WORKSHEET_NAME,
            trigger_type: secBTrigger,
            delivery_id: _buildDeliveryId(
              ssId + "|" + TARGET_WORKSHEET_NAME + "|" + secBTrigger + "|" + offset + "|" + chunk.length
            ),
            edited_range: editedRangeA1,
            edited_rows: chunk,
            reconcile_recommended: offset + BATCH_SIZE >= editedRows.length,
          });
        }

        if (hasBlankRow) {
          snapshotPayloads.push({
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
      }
    }
  } finally {
    lock.releaseLock();
  }

  for (let p = 0; p < snapshotPayloads.length; p++) {
    _postToBackend(cfg.baseUrl + "/sheets-sync/webhook", cfg.secret, snapshotPayloads[p]);
  }
}

function onInstallableChange(e) {
  if (!e) return;
  const changeType = String(e.changeType || "").toUpperCase();
  if (
    changeType === "REMOVE_ROW" ||
    changeType === "INSERT_ROW" ||
    changeType === "INSERT_COLUMN" ||
    changeType === "REMOVE_COLUMN" ||
    changeType === "OTHER"
  ) {
    const ss = e.source || SpreadsheetApp.getActive();
    const targetSheet = ss.getSheetByName(TARGET_WORKSHEET_NAME);
    if (!targetSheet) return;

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
  }
}

function HNA_TEST_WEBHOOK_NOW() {
  const ss = SpreadsheetApp.getActive();
  const targetSheet = ss.getSheetByName(TARGET_WORKSHEET_NAME);
  if (!targetSheet) {
    throw new Error("Worksheet '" + TARGET_WORKSHEET_NAME + "' was not found in this spreadsheet.");
  }
  const cfg = _getConfig();
  const ssId = ss.getId() || TARGET_SPREADSHEET_ID;
  const result = _postToBackend(cfg.baseUrl + "/sheets-sync/webhook", cfg.secret, {
    spreadsheet_id: ssId,
    worksheet_name: TARGET_WORKSHEET_NAME,
    trigger_type: "sheet_edit",
    delivery_id: _buildDeliveryId(ssId + "|" + TARGET_WORKSHEET_NAME + "|manual-webhook-test"),
    edited_range: "B5",
    edited_rows: [],
    reconcile_recommended: true,
  });
  try {
    SpreadsheetApp.getUi().alert(
      result.ok
        ? "HNA Webhook Verified! HTTP " + result.code + "\n\nResponse:\n" + result.body
        : "HNA Webhook Failed (HTTP " + result.code + "):\n" + result.body
    );
  } catch (_uiErr) {
    console.log("HNA_TEST_WEBHOOK_NOW result:", JSON.stringify(result));
  }
  return result;
}

function HNA_SCHEDULED_RECONCILE() {
  const cfg = _getConfig();
  return _postToBackend(cfg.baseUrl + "/sheets-sync/reconcile-scheduled", cfg.secret, {
    triggered_at: new Date().toISOString(),
  });
}
