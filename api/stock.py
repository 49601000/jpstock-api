"""
api/edinet.py  –  Vercel Serverless Function
GET /api/edinet?ticker=7203.T&days=90

EDINET API v2 から以下を取得:
  - 公開買付 (TOB)        docTypeCode=  B
  - 大量保有報告          docTypeCode= 120,121,122,123,124
  - 自社株買い            docTypeCode= 130,131 (変更報告含む)
"""
from http.server import BaseHTTPRequestHandler
import json, urllib.parse, urllib.request, datetime, traceback, os, re


EDINET_BASE = "https://api.edinet-fsa.go.jp/api/v2"
EDINET_KEY  = os.environ.get("EDINET_API_KEY", "")   # 任意：取得すると制限緩和

# ── docTypeCode マッピング ──
EVENT_TYPES = {
    # 公開買付
    "B01": {"label": "公開買付届出書",             "category": "TOB"},
    "B02": {"label": "公開買付撤回届出書",          "category": "TOB"},
    "B03": {"label": "公開買付報告書",              "category": "TOB"},
    "B04": {"label": "意見表明報告書",              "category": "TOB"},
    "B05": {"label": "対質問回答報告書",            "category": "TOB"},
    # 大量保有
    "120": {"label": "大量保有報告書",              "category": "LARGE_HOLDING"},
    "121": {"label": "大量保有報告書(特例)",        "category": "LARGE_HOLDING"},
    "122": {"label": "変更報告書(大量保有)",        "category": "LARGE_HOLDING"},
    "123": {"label": "変更報告書(大量保有特例)",    "category": "LARGE_HOLDING"},
    "124": {"label": "大量保有報告書(共同保有者)",  "category": "LARGE_HOLDING"},
    # 自社株買い
    "130": {"label": "自己株券買付状況報告書",      "category": "BUYBACK"},
    "131": {"label": "自己株券買付状況報告書(臨)",  "category": "BUYBACK"},
}

CATEGORY_META = {
    "TOB":           {"icon": "🏹", "color": "#f5c842", "label": "公開買付（TOB）"},
    "LARGE_HOLDING": {"icon": "📊", "color": "#5ba3f5", "label": "大量保有報告"},
    "BUYBACK":       {"icon": "🔄", "color": "#3ecc8a", "label": "自社株買い"},
}


def _get(url: str) -> dict:
    req = urllib.request.Request(url, headers={"User-Agent": "jpstock-app/1.0"})
    with urllib.request.urlopen(req, timeout=15) as r:
        return json.loads(r.read().decode())


def _edinet_docs(date_str: str) -> list:
    """指定日の書類一覧を取得"""
    url = f"{EDINET_BASE}/documents.json?date={date_str}&type=2"
    if EDINET_KEY:
        url += f"&Subscription-Key={EDINET_KEY}"
    try:
        data = _get(url)
        return data.get("results", [])
    except Exception:
        return []


def _normalize_ticker(ticker: str) -> str:
    """7203.T → 7203"""
    return ticker.replace(".T", "").replace(".OS", "").strip()


def search_edinet(ticker: str, days: int = 90) -> list:
    """
    過去 days 日分の EDINET 書類からティッカー関連のイベントを取得。
    EDINET は証券コードで検索できないため、企業名・コードを書類一覧から照合。
    """
    code4 = _normalize_ticker(ticker)  # "7203"
    events = []
    seen   = set()

    today = datetime.date.today()
    # API制限を考慮して週次でまとめてフェッチ
    dates_to_check = []
    for i in range(days):
        d = today - datetime.timedelta(days=i)
        if d.weekday() < 5:  # 平日のみ
            dates_to_check.append(d.strftime("%Y-%m-%d"))

    # 最大60日分（APIレート制限対策）
    dates_to_check = dates_to_check[:60]

    for date_str in dates_to_check:
        docs = _edinet_docs(date_str)
        for doc in docs:
            doc_type = str(doc.get("docTypeCode", ""))
            if doc_type not in EVENT_TYPES:
                continue

            # 証券コードが一致するか確認
            sec_code = str(doc.get("secCode", "") or "").replace(" ", "")
            filer    = doc.get("filerName", "") or ""

            # 4桁コード or 5桁コード（末尾0付き）で照合
            matches = (
                sec_code == code4
                or sec_code == code4 + "0"
                or sec_code.startswith(code4)
            )

            if not matches:
                continue

            doc_id = doc.get("docID", "")
            if doc_id in seen:
                continue
            seen.add(doc_id)

            meta = EVENT_TYPES[doc_type]
            cat  = CATEGORY_META[meta["category"]]

            # EDINET 書類ビューアURL
            view_url = f"https://disclosure2.edinet-fsa.go.jp/WZEK0040.aspx?S1{doc_id}"

            events.append({
                "doc_id":       doc_id,
                "date":         date_str,
                "category":     meta["category"],
                "category_label": cat["label"],
                "category_icon":  cat["icon"],
                "category_color": cat["color"],
                "doc_type":     doc_type,
                "doc_label":    meta["label"],
                "filer":        filer,
                "sec_code":     sec_code,
                "period_start": doc.get("periodStart"),
                "period_end":   doc.get("periodEnd"),
                "submit_dt":    doc.get("submitDateTime"),
                "url":          view_url,
                "edinet_code":  doc.get("edinetCode"),
            })

    # 日付降順ソート
    events.sort(key=lambda x: x["date"], reverse=True)
    return events


class handler(BaseHTTPRequestHandler):
    def do_OPTIONS(self):
        self.send_response(200)
        self.send_header("Access-Control-Allow-Origin", "*")
        self.send_header("Access-Control-Allow-Methods", "GET, OPTIONS")
        self.send_header("Access-Control-Allow-Headers", "Content-Type")
        self.end_headers()

    def do_GET(self):
        parsed  = urllib.parse.urlparse(self.path)
        params  = urllib.parse.parse_qs(parsed.query)
        ticker  = (params.get("ticker", [""])[0] or "").strip().upper()
        days    = int(params.get("days", ["90"])[0] or 90)

        self.send_response(200)
        self.send_header("Access-Control-Allow-Origin", "*")
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.end_headers()

        if not ticker:
            self.wfile.write(json.dumps({"error": "ticker required"}).encode())
            return

        if ticker.isdigit() and len(ticker) == 4:
            ticker += ".T"

        try:
            events = search_edinet(ticker, days=min(days, 180))
            result = {
                "ticker": ticker,
                "days":   days,
                "total":  len(events),
                "summary": {
                    "TOB":           sum(1 for e in events if e["category"] == "TOB"),
                    "LARGE_HOLDING": sum(1 for e in events if e["category"] == "LARGE_HOLDING"),
                    "BUYBACK":       sum(1 for e in events if e["category"] == "BUYBACK"),
                },
                "events": events,
            }
            self.wfile.write(json.dumps(result, ensure_ascii=False).encode())
        except Exception as e:
            err = {"error": str(e), "trace": traceback.format_exc()[-400:]}
            self.wfile.write(json.dumps(err, ensure_ascii=False).encode())

    def log_message(self, *args):
        pass
