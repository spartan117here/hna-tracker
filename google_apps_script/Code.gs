/**
 * Pothys Swarna Mahal HNA Tracker — Google Apps Script Real-Time Sync Bridge
 *
 * SETUP:
 * 1. Open Extensions -> Apps Script inside your Google Spreadsheet.
 * 2. Paste this file into Code.gs and save.
 * 3. Run Project Settings -> Script Properties and set:
 *    - HNA_BACKEND_BASE_URL = https://<your-render-backend>.onrender.com/api/v1
 *    - HNA_WEBHOOK_SECRET   = <matches GOOGLE_SHEETS_WEBHOOK_SECRET on Render>
 *    - HNA_HEADER_ROWS_JSON = {"Guest Tracker": 23}   (optional map of sheetName -> 1-based header row; defaults to 1)
 * 4. Run HNA_SETUP_TRIGGERS() once (or use custom menu HNA Tracker Sync -> Install Triggers)
 *    to attach:
 *    - Installable onEdit trigger (batched edits & multi-row bulk pastes)
 *    - Installable onChange trigger (structural row inserts / deletions / pastes)
 *    - Time-driven 5-minute safety reconciliation trigger
 *
 * LOOP & FLOOD SAFETY:
 * - Never fires one HTTP request per individual cell when pasting ranges: reads entire affected row range in one call.
 * - Ignores edits at or above headerRow.
 * - Sends deterministic delivery_id + HMAC-SHA256 signature for backend deduplication and authentication.
 * - Backend never writes back into tracked spreadsheet cells, preventing infinite sync loops.
 */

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
  const managed = new Set(["onInstallableEdit", "onInstallableChange", "HNA_SCHEDULED_RECONCILE"]);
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
  const baseUrl = (props.getProperty("HNA_BACKEND_BASE_URL") || "").replace(/\/+$/, "");
  const secret = props.getProperty("HNA_WEBHOOK_SECRET") || "";
  let headerRows = {};
  try {
    headerRows = JSON.parse(props.getProperty("HNA_HEADER_ROWS_JSON") || "{}");
  } catch (_err) {
    headerRows = {};
  }
  if (!baseUrl || !secret) {
    throw new Error("Configure HNA_BACKEND_BASE_URL and HNA_WEBHOOK_SECRET in Script Properties.");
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
  if (headerRowsMap && typeof headerRowsMap[sheetName] === "number") {
    return headerRowsMap[sheetName];
  }
  // Auto-check row 23 for documented PSM HNI Invite Tracker template, otherwise row 1
  if (sheet.getLastRow() >= 23) {
    const r23 = sheet.getRange(23, 1, 1, Math.min(sheet.getLastColumn(), 15)).getValues()[0];
    const joined = r23.map((v) => String(v || "").toLowerCase()).join("|");
    if (joined.includes("cust id") || joined.includes("customers name")) {
      return 23;
    }
  }
  return 1;
}

function _hmacHex(secret, body) {
  const sigBytes = Utilities.computeHmacSha256Signature(body, secret);
  return sigBytes.map((b) => ("0" + (b & 0xff).toString(16)).slice(-2)).join("");
}

function _hashString(text) {
  const digest = Utilities.computeDigest(Utilities.DigestAlgorithm.SHA_256, text);
  return digest.map((b) => ("0" + (b & 0xff).toString(16)).slice(-2)).join("").slice(0, 48);
}

function _postToBackend(url, secret, payload) {
  const body = JSON.stringify(payload);
  const signature = "sha256=" + _hmacHex(secret, body);
  const resp = UrlFetchApp.fetch(url, {
    method: "post",
    contentType: "application/json",
    muteHttpExceptions: true,
    payload: body,
    headers: {
      "X-HNA-Webhook-Secret": secret,
      "X-HNA-Webhook-Signature": signature,
    },
  });
  const code = resp.getResponseCode();
  if (code < 200 || code >= 300) {
    console.error("HNA sync webhook error HTTP " + code + ": " + resp.getContentText());
  }
  return { code, body: resp.getContentText() };
}

function onInstallableEdit(e) {
  if (!e || !e.range) return;
  const lock = LockService.getScriptLock();
  if (!lock.tryLock(15000)) return;

  try {
    const cfg = _getConfig();
    const range = e.range;
    const sheet = range.getSheet();
    const sheetName = sheet.getName();
    const ssId = sheet.getParent().getId();

    const headerRow = _resolveHeaderRow(sheet, sheetName, cfg.headerRows);
    const dataStartRow = headerRow + 1;
    const rowStart = Math.max(range.getRow(), dataStartRow);
    const rowEnd = range.getLastRow();
    if (rowEnd < dataStartRow) return;

    const lastCol = sheet.getLastColumn();
    if (lastCol <= 0) return;

    const headers = sheet.getRange(headerRow, 1, 1, lastCol).getValues()[0];
    const rowCount = rowEnd - rowStart + 1;
    const grid = sheet.getRange(rowStart, 1, rowCount, lastCol).getValues();

    const editedRows = [];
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
        values[_colLetter(c + 1) + "::" + hdr] = cellVal instanceof Date ? Utilities.formatDate(cellVal, Session.getScriptTimeZone(), "yyyy-MM-dd") : cellVal;
      }
      if (hasNonEmpty) {
        editedRows.push({ row_number: rowNum, values: values });
      }
    }

    const triggerType = rowCount > 1 ? "paste" : "edit";
    if (editedRows.length === 0) {
      // Single-row or multi-row clear to blank -> trigger safe backend reconciliation without hard-deleting history
      _postToBackend(cfg.baseUrl + "/sheets-sync/webhook", cfg.secret, {
        spreadsheet_id: ssId,
        worksheet_name: sheetName,
        trigger_type: "remove_row",
        delivery_id: _hashString(ssId + "|" + sheetName + "|rm|" + rowStart + "-" + rowEnd + "|" + Date.now()),
        edited_rows: [],
        reconcile_recommended: true,
      });
      return;
    }

    // Chunk oversized pastes cleanly into batches of 200 rows
    const BATCH_SIZE = 200;
    for (let offset = 0; offset < editedRows.length; offset += BATCH_SIZE) {
      const chunk = editedRows.slice(offset, offset + BATCH_SIZE);
      const deliveryId = _hashString(ssId + "|" + sheetName + "|" + JSON.stringify(chunk) + "|" + Math.floor(Date.now() / 1000));
      _postToBackend(cfg.baseUrl + "/sheets-sync/webhook", cfg.secret, {
        spreadsheet_id: ssId,
        worksheet_name: sheetName,
        trigger_type: triggerType,
        delivery_id: deliveryId,
        edited_rows: chunk,
        reconcile_recommended: false,
      });
    }
  } finally {
    lock.releaseLock();
  }
}

function onInstallableChange(e) {
  if (!e) return;
  const changeType = String(e.changeType || "").toUpperCase();
  if (changeType === "REMOVE_ROW" || changeType === "OTHER" || changeType === "INSERT_ROW") {
    const ss = e.source || SpreadsheetApp.getActive();
    const sheet = ss.getActiveSheet();
    if (!sheet) return;
    const cfg = _getConfig();
    _postToBackend(cfg.baseUrl + "/sheets-sync/webhook", cfg.secret, {
      spreadsheet_id: ss.getId(),
      worksheet_name: sheet.getName(),
      trigger_type: changeType === "REMOVE_ROW" ? "remove_row" : "change",
      delivery_id: _hashString(ss.getId() + "|" + sheet.getName() + "|" + changeType + "|" + Math.floor(Date.now() / 2000)),
      edited_rows: [],
      reconcile_recommended: true,
    });
  }
}

function HNA_SCHEDULED_RECONCILE() {
  const cfg = _getConfig();
  _postToBackend(cfg.baseUrl + "/sheets-sync/reconcile-scheduled", cfg.secret, {
    triggered_at: new Date().toISOString(),
  });
}
