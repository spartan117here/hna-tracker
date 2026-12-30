import json
from pathlib import Path
import shutil
import subprocess

import pytest


@pytest.mark.skipif(shutil.which("node") is None, reason="Node.js runtime required to evaluate Code.gs")
def test_apps_script_code_gs_routes_section_a_b_and_cold_start_retries():
    code_path = Path(__file__).resolve().parents[2] / "google_apps_script" / "Code.gs"
    assert code_path.exists()

    runner = r"""
const fs = require("node:fs");
const vm = require("node:vm");
const crypto = require("node:crypto");

const source = fs.readFileSync(process.argv[1], "utf-8");

function makeHarness(rowsByIndex, fetchBehavior) {
  const calls = [];
  const sleepCalls = [];
  let attempt = 0;
  const mockSheet = {
    getName: () => "Guest Tracker",
    getParent: () => ({ getId: () => "1X11t4N_eX6DNosv3LIugFzVMtlQzK5GrUQsFxMJt6VM" }),
    getLastRow: () => Math.max(...Object.keys(rowsByIndex).map(Number), 23),
    getLastColumn: () => 14,
    getRange: (startRow, startCol, numRows, numCols) => ({
      getValues: () => {
        const out = [];
        for (let r = startRow; r < startRow + numRows; r++) {
          const row = rowsByIndex[r] || [];
          const slice = [];
          for (let c = startCol - 1; c < startCol - 1 + numCols; c++) {
            slice.push(c < row.length ? row[c] : "");
          }
          out.push(slice);
        }
        return out;
      },
    }),
  };

  const sandbox = {
    console: { log: () => {}, warn: () => {}, error: () => {} },
    PropertiesService: {
      getScriptProperties: () => ({
        getProperty: (k) => {
          if (k === "HNA_WEBHOOK_SECRET") return "test-webhook-secret-xyz";
          if (k === "HNA_BACKEND_BASE_URL") return "https://hna-tracker.onrender.com/api/v1";
          if (k === "HNA_HEADER_ROWS_JSON") return '{"Guest Tracker": 23}';
          return null;
        },
      }),
    },
    LockService: {
      getScriptLock: () => ({ tryLock: () => true, releaseLock: () => {} }),
    },
    Session: { getScriptTimeZone: () => "Asia/Kolkata" },
    Utilities: {
      DigestAlgorithm: { SHA_256: "SHA_256" },
      Charset: { UTF_8: "UTF_8" },
      getUuid: () => "uuid-1234-5678",
      sleep: (ms) => sleepCalls.push(ms),
      formatDate: (d) => d.toISOString().slice(0, 10),
      computeHmacSha256Signature: (body, secret) =>
        Array.from(crypto.createHmac("sha256", secret).update(body, "utf-8").digest()).map((b) =>
          b > 127 ? b - 256 : b
        ),
      computeDigest: (_alg, text) =>
        Array.from(crypto.createHash("sha256").update(text, "utf-8").digest()).map((b) =>
          b > 127 ? b - 256 : b
        ),
    },
    UrlFetchApp: {
      fetch: (url, opts) => {
        attempt += 1;
        calls.push({ url, body: JSON.parse(opts.payload), headers: opts.headers });
        const res = fetchBehavior ? fetchBehavior(attempt, url) : { code: 200, body: '{"status":"completed"}' };
        return { getResponseCode: () => res.code, getContentText: () => res.body };
      },
    },
    SpreadsheetApp: {
      getActive: () => ({
        getId: () => "1X11t4N_eX6DNosv3LIugFzVMtlQzK5GrUQsFxMJt6VM",
        getSheetByName: (name) => (name === "Guest Tracker" ? mockSheet : null),
      }),
    },
  };
  vm.runInNewContext(source, sandbox);
  return { sandbox, mockSheet, calls, sleepCalls };
}

const header23 = [
  "", "Cust ID", "Customers Name", "Mobile number", "Cust Category", "Source",
  "Cust Invite person", "Gold -  Weight", "Diamond - Cts", "Silver - Weight",
  "Feb 6th ", "M/A/E (Morning/Afternoon/Evening)", "Feb 7th ", "M/A/E (Morning/Afternoon/Evening)",
];

const h1 = makeHarness({ 23: header23 });
h1.sandbox.onInstallableEdit({
  range: { getSheet: () => h1.mockSheet, getRow: () => 7, getLastRow: () => 7, getA1Notation: () => "C7" },
});
h1.sandbox.onInstallableEdit({
  range: { getSheet: () => h1.mockSheet, getRow: () => 23, getLastRow: () => 23, getA1Notation: () => "C23" },
});
h1.sandbox.onInstallableEdit({
  range: { getSheet: () => h1.mockSheet, getRow: () => 20, getLastRow: () => 25, getA1Notation: () => "B20:N25" },
});

const h2 = makeHarness(
  {
    23: header23,
    24: ["", "CUST-1", "Meenakshi", "9840100001", "VIP", "Chromepet", "Staff A", 0, 1.5, 0, "Confirmed", "Morning", "", ""],
    25: ["", "", "", "", "", "", "", "", "", "", "", "", "", ""],
  },
  (att) => (att <= 2 ? { code: 503, body: "Cold start" } : { code: 200, body: '{"status":"completed"}' })
);
h2.sandbox.onInstallableEdit({
  range: { getSheet: () => h2.mockSheet, getRow: () => 24, getLastRow: () => 25, getA1Notation: () => "B24:N25" },
});

console.log(JSON.stringify({
  h1_triggers: h1.calls.map((c) => c.body.trigger_type),
  h1_sig0: h1.calls[0].headers["X-HNA-Webhook-Signature"],
  h2_sleeps: h2.sleepCalls,
  h2_triggers: h2.calls.map((c) => c.body.trigger_type),
  h2_gold: h2.calls[0].body.edited_rows[0].values["H::Gold -  Weight"],
  h2_f6_sess: h2.calls[0].body.edited_rows[0].values["L::M/A/E (Morning/Afternoon/Evening)"],
}));
"""
    proc = subprocess.run(
        ["node", "-e", runner, str(code_path)],
        capture_output=True,
        text=True,
        check=True,
    )
    out = json.loads(proc.stdout.strip())
    assert out["h1_triggers"] == ["section_a_edit", "header_edit", "sheet_edit"]
    assert out["h1_sig0"].startswith("sha256=")
    assert len(out["h1_sig0"]) == 71
    assert out["h2_sleeps"] == [10000, 20000]
    assert out["h2_triggers"] == ["paste", "paste", "paste", "remove_row"]
    assert out["h2_gold"] == 0
    assert out["h2_f6_sess"] == "Morning"
