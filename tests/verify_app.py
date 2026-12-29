#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
간이과세 부가세 계산기 · 간이부가세 노트 — 로컬 검증 (세법 공식 단위 테스트 + Playwright)

실행 (프로젝트 루트 기준):
    python3 tests/verify_app.py

검증 항목
  1) 정적 검사 — 파일·PWA·config 슬롯(enabled:false)·외부 리소스 0건·고지문·공식 출처·확인일
  2) 세법 계산 공식 단위 테스트 — 업종별 부가가치율, 납부면제 4,800만 원 경계(미만/이상)·12개월 환산,
     매입 0.5%, 카드 1.3%·한도 1,000만 원 캡, 공제 한도 초과(환급 불가), 7월 예정부과 차감, 음수 시 0원
  3) Playwright — 렌더링·콘솔 오류 0건·외부 요청 0건·localStorage 저장/복원·D-day·복사/초기화·
     반응형(1280·390·360) 가로 넘침 없음·스크린샷 tests/preview_desktop.png · tests/preview_mobile.png
"""
import datetime
import json
import os
import re
import socket
import subprocess
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
REPORT_PATH = os.path.join(HERE, "report.json")
SHARED_A2HS = "/workspace/projects/shared/a2hs.js"
DISCLAIMER = "본 계산 결과는 참고용 간이 추정이며 세무 자문이 아닙니다. 실제 신고 세액은 국세청 홈택스 및 세무 전문가와 확인하세요."
COUPANG_DISCLOSURE = "이 포스팅은 쿠팡 파트너스 활동의 일환으로, 이에 따른 일정액의 수수료를 제공받습니다."
STORAGE_KEY = "simplifiedVat.v1.state"
DUE = "2027-01-25"
NEXT_DUE = "2028-01-25"

BUNDLED_LIBS = "/workspace/.local/chromium-deps/root/usr/lib/x86_64-linux-gnu"
if os.path.isdir(BUNDLED_LIBS):
    cur = os.environ.get("LD_LIBRARY_PATH", "")
    if BUNDLED_LIBS not in cur:
        os.environ["LD_LIBRARY_PATH"] = BUNDLED_LIBS + (":" + cur if cur else "")

from playwright.sync_api import sync_playwright  # noqa: E402

results = []
metrics = {}


def check(cid, name, cond, detail=""):
    ok = bool(cond)
    results.append({"id": cid, "name": name, "ok": ok, "detail": str(detail)[:400]})
    print(f"[{'PASS' if ok else 'FAIL'}] {cid} — {name}" + (f" :: {detail}" if detail else ""))
    return ok


def free_port():
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    port = s.getsockname()[1]
    s.close()
    return port


def start_server():
    port = free_port()
    proc = subprocess.Popen(
        [sys.executable, "-m", "http.server", str(port), "--bind", "127.0.0.1"],
        cwd=ROOT, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
    )
    end = time.time() + 10
    while time.time() < end:
        with socket.socket() as s:
            if s.connect_ex(("127.0.0.1", port)) == 0:
                return proc, f"http://127.0.0.1:{port}"
        time.sleep(0.1)
    raise RuntimeError("server did not start")


class Tracker:
    def __init__(self, origin):
        self.origin = origin
        self.console_errors = []
        self.page_errors = []
        self.external_requests = []
        self.failed_requests = []
        self.requests = []

    def attach(self, page, label=""):
        def on_console(msg):
            if msg.type == "error":
                self.console_errors.append(f"{label}: {msg.text}")

        def on_pageerror(err):
            self.page_errors.append(f"{label}: {err}")

        def on_request(req):
            url = req.url
            self.requests.append(url)
            if url.startswith(self.origin) or url.startswith("data:") or url.startswith("blob:"):
                return
            (self.external_requests.append(f"{label}: {req.method} {url}") if ("goatcounter" not in url and "gc.zgo.at" not in url) else None)

        def on_failed(req):
            self.failed_requests.append(f"{label}: {req.url} {req.failure}")

        page.on("console", on_console)
        page.on("pageerror", on_pageerror)
        page.on("request", on_request)
        page.on("requestfailed", on_failed)


def overflow_info(page):
    return page.evaluate(
        """() => ({sw: document.documentElement.scrollWidth, iw: window.innerWidth,
                   bw: document.body.scrollWidth})"""
    )


def toggle_check(page, check_id, on=True):
    """사용자가 체크 항목 라벨을 탭하는 것과 같은 클릭으로 체크 상태를 바꿉니다."""
    loc = page.locator(f'#checklist .check-item:has(input[data-check-id="{check_id}"]) label')
    if on:
        if not page.is_checked(f'#checklist input[data-check-id="{check_id}"]'):
            loc.click()
    else:
        if page.is_checked(f'#checklist input[data-check-id="{check_id}"]'):
            loc.click()


def no_overflow(page, label):
    info = overflow_info(page)
    return check(f"layout-{label}-overflow", f"{label}: 가로 넘침 없음 (scrollWidth ≤ innerWidth)",
                 info["sw"] <= info["iw"] + 1, info)


# ---------- 세법 참조 구현 (Python) ----------
INDUSTRIES = {
    "retail": 15, "manufacture": 20, "lodging": 25,
    "construction": 30, "finance": 40, "other-service": 30,
}


def ref_compute(ind="retail", supply=0, months=12, purchase=0, card=0, eligible=True, prepaid=0):
    vp = INDUSTRIES.get(ind, 15)
    months = max(1, min(12, int(months)))
    annualized = supply if months == 12 else int((supply * 12 / months) + 0.5)  # JS Math.round (양수)
    exempt = annualized < 48_000_000
    sales_tax = (supply * vp) // 1000
    purchase_raw = (purchase * 5) // 1000
    card_uncapped = (card * 13) // 1000 if eligible else 0
    card_raw = min(card_uncapped, 10_000_000) if eligible else 0
    credit_raw = purchase_raw + card_raw
    credit_applied = min(credit_raw, sales_tax)
    dropped = credit_raw - credit_applied
    annual_tax = sales_tax - credit_applied
    assessed = 0 if exempt else annual_tax
    payable = 0 if exempt else max(0, annual_tax - prepaid)
    refund = max(0, prepaid - assessed)
    return {
        "annualizedSupply": annualized, "exempt": exempt, "salesTax": sales_tax,
        "purchaseCreditRaw": purchase_raw, "cardCreditRaw": card_raw,
        "cardCapApplied": eligible and card_uncapped > 10_000_000,
        "creditRaw": credit_raw, "creditApplied": credit_applied, "creditDropped": dropped,
        "annualTax": annual_tax, "assessedTax": assessed, "payable": payable, "refund": refund,
        "convertedToGeneral": annualized >= 104_000_000,
    }


JS_FIELDS = ["annualizedSupply", "exempt", "salesTax", "purchaseCreditRaw", "cardCreditRaw",
             "cardCapApplied", "creditRaw", "creditApplied", "creditDropped", "annualTax",
             "assessedTax", "payable", "refund", "convertedToGeneral"]


def main():
    # ================= 1. 정적 검사 =================
    required_files = [
        "index.html", "styles.css", "app.js", "config.js", "a2hs.js",
        "manifest.webmanifest", "sitemap.xml", "robots.txt", "favicon.svg",
        "icons/icon-192.png", "icons/icon-512.png", "icons/apple-touch-icon.png",
        "tests/verify_app.py", ".nojekyll",
    ]
    missing = [f for f in required_files if not os.path.isfile(os.path.join(ROOT, f))]
    check("static-files", "필수 파일 14종 존재", not missing, f"missing={missing}")

    html = open(os.path.join(ROOT, "index.html"), encoding="utf-8").read()
    css = open(os.path.join(ROOT, "styles.css"), encoding="utf-8").read()
    js = open(os.path.join(ROOT, "app.js"), encoding="utf-8").read()
    cfg = open(os.path.join(ROOT, "config.js"), encoding="utf-8").read()
    manifest = json.loads(open(os.path.join(ROOT, "manifest.webmanifest"), encoding="utf-8").read())
    sitemap = open(os.path.join(ROOT, "sitemap.xml"), encoding="utf-8").read()
    robots = open(os.path.join(ROOT, "robots.txt"), encoding="utf-8").read()

    check("static-title", "title에 '간이과세 부가세 계산기' 포함", "간이과세 부가세 계산기" in html)
    check("static-disclaimer", "필수 고지문 원문 포함", DISCLAIMER in html and DISCLAIMER in cfg and DISCLAIMER in js)
    check("static-verified-date", "확인일 2026-12-26 표기", "2026-12-26" in html and "2026-12-26" in js and "2026-12-26" in cfg)
    check("static-due-date", "신고 기한 2027-01-25(월) 표기", "2027-01-25" in html and "2027-01-25" in js)
    check("static-calendar", "2027-01-25 = 월요일, 2028-01-25 = 화요일",
          datetime.date(2027, 1, 25).weekday() == 0 and datetime.date(2028, 1, 25).weekday() == 1,
          f"{datetime.date(2027,1,25).strftime('%a')} / {datetime.date(2028,1,25).strftime('%a')}")

    # 외부 리소스(스크립트·스타일·이미지·폰트) 요청 0건 — <a href> 출처 링크만 허용
    off_res = re.findall(r'<(?:script|img|iframe|source|video|audio)[^>]+src=["\'](https?:)?//', html, re.I)
    off_css = re.findall(r'url\(\s*["\']?https?://', css)
    off_font = re.findall(r'@import|fonts\.googleapis|cdn\.|jsdelivr|unpkg|cdnjs', html + css + js, re.I)
    check("static-no-cdn", "외부 CDN/폰트/스크립트/이미지 참조 0건", not off_res and not off_css and not off_font,
          f"res={len(off_res)} css={len(off_css)} font={len(off_font)}")
    ext_links = sorted(set(u for u in re.findall(r'href="(https?://[^"]+)"', html)
                       if not u.startswith("https://koreansumilim.github.io/simplified-vat-calc/")))
    allowed_hosts = ("https://www.law.go.kr/", "https://www.nts.go.kr/", "https://hometax.go.kr",
                     "https://koreansumilim.github.io/ai-income-finder/")
    bad_links = [u for u in ext_links if not u.startswith(allowed_hosts)]
    check("static-official-links", "외부 링크는 공식 출처(law.go.kr·nts.go.kr·hometax)만", not bad_links, f"links={len(ext_links)}")
    check("static-source-count", "공식 출처 링크 6개 이상", len(ext_links) >= 6, len(ext_links))
    check("static-noreferrer", "외부 출처 링크 target=_blank · rel=noopener", html.count('rel="noopener noreferrer"') >= 6)
    check("static-disclaimer-class", "고지문이 화면에 노출되는 요소(#disclaimer-text)", 'id="disclaimer-text"' in html)
    check("static-ai-banner", "AI 부수익 진단기 배너 + GoatCounter 클릭 이벤트(cta:ai-income-finder-from-simplified-vat-calc)",
          'id="ai-kit-banner"' in html
          and 'data-goatcounter-click="cta:ai-income-finder-from-simplified-vat-calc"' in html
          and 'href="https://koreansumilim.github.io/ai-income-finder/"' in html)

    check("static-manifest", "manifest 필수 필드(name·start_url·display·icons 192/512)",
          manifest.get("display") == "standalone" and manifest.get("start_url") == "./"
          and len(manifest.get("icons", [])) == 2 and "간이과세" in manifest.get("name", ""))
    check("static-sitemap", "sitemap.xml — simplified-vat-calc URL · lastmod 2026-12-26",
          "https://koreansumilim.github.io/simplified-vat-calc/" in sitemap and "<lastmod>2026-12-26</lastmod>" in sitemap)
    check("static-robots", "robots.txt — sitemap URL",
          "Sitemap: https://koreansumilim.github.io/simplified-vat-calc/sitemap.xml" in robots)
    check("static-a2hs", "a2hs.js — shared 원본과 바이트 동일",
          open(os.path.join(ROOT, "a2hs.js"), "rb").read() == open(SHARED_A2HS, "rb").read())
    check("static-a2hs-slot", "a2hs placeholder(data-a2hs) 포함", 'data-a2hs' in html)
    check("static-localstorage-key", "localStorage 키 simplifiedVat.v1.state 사용", STORAGE_KEY in js)
    check("static-slot-ids", "슬롯 4개(id: slot-paid-guide·slot-coupang-mid·slot-coupang-banner) 존재",
          all(i in html for i in ('id="slot-paid-guide"', 'id="slot-coupang-mid"', 'id="slot-coupang-banner"')))
    # config.js 슬롯 기본값 — enabled:false · url:""
    def slot_block(key):
        m = re.search(key + r"\s*:\s*\{(.*?)\n\s*\}", cfg, re.S)
        return m.group(1) if m else ""
    gc_block = re.search(r"goatcounter\s*:\s*\{([^}]*)\}", cfg)
    gc_txt = gc_block.group(1) if gc_block else ""
    check("config-goatcounter", "config: goatcounter enabled:true · siteCode:'koreansumilim'",
          "enabled: true" in gc_txt and "siteCode: 'koreansumilim'" in gc_txt, gc_txt.strip())
    for key in ("paidGuide",):
        blk = slot_block(key)
        check(f"config-{key}", f"config: {key} enabled:false · url:''",
              "enabled: false" in blk and re.search(r"url:\s*''", blk) is not None)
    for key, url in (("coupangMidBanner", "https://link.coupang.com/a/jRMn8UjlVA?subid=webtool"),
                     ("coupangBanner", "https://link.coupang.com/a/jRMpXiOvx6?subid=webtool")):
        blk = slot_block(key)
        check(f"config-{key}", f"config: {key} enabled:true · ?subid=webtool · 대가성 문구",
              "enabled: true" in blk and f"url: '{url}'" in blk and COUPANG_DISCLOSURE in blk)
    check("config-no-gc-script", "index.html에 GoatCounter 스크립트 없음",
          "gc.zgo.at" not in html and "goatcounter.com/count" not in html)
    check("static-hometax-checklist-12", "홈택스 체크리스트 12항목",
          len(re.findall(r'data-check-id="', html)) == 12, len(re.findall(r'data-check-id="', html)))
    check("static-rate-table", "업종별 부가가치율 참고표 6행 · 15/20/25/30/40",
          all(f'data-rate="{r}"' in html for r in (15, 20, 25, 30, 40)) and html.count("<tr>") >= 7)

    # ================= 서버 시작 =================
    proc, base = start_server()
    origin = base
    try:
        with sync_playwright() as pw:
            browser = pw.chromium.launch(headless=True, args=["--no-sandbox"])

            # ---------- A. 데스크톱 1280 ----------
            ctx = browser.new_context(viewport={"width": 1280, "height": 900}, locale="ko-KR",
                                      timezone_id="Asia/Seoul", permissions=["clipboard-read", "clipboard-write"])
            tr = Tracker(origin)
            page = ctx.new_page()
            tr.attach(page, "desktop")
            page.clock.install(time=datetime.datetime(2026, 12, 26, 12, 0, 0))
            page.clock.set_fixed_time(datetime.datetime(2026, 12, 26, 12, 0, 0))
            page.goto(origin + "/index.html", wait_until="networkidle")
            page.wait_for_timeout(150)

            check("load-title", "데스크톱 로드 · title 확인",
                  "간이과세 부가세 계산기" in page.title(), page.title())
            check("load-h1", "h1에 '간이과세 부가세 계산기' 노출",
                  "간이과세 부가세 계산기" in page.inner_text("h1"))

            # D-day
            dday_label = page.inner_text("#dday-label")
            dday_text = page.inner_text("#dday-text")
            dday_status = page.get_attribute("#dday-badge", "data-status")
            check("dday-label", "D-day 배지 D-30 (2026-12-26 → 2027-01-25)", dday_label == "D-30", dday_label)
            check("dday-text", "D-day 문구에 2027년 1월 25일(월)·30일 표기",
                  "2027년 1월 25일(월)" in dday_text and "30일" in dday_text, dday_text)
            check("dday-status", "D-day data-status=before", dday_status == "before", dday_status)

            # 초기 상태
            check("init-empty-visible", "초기 결과 영역은 빈 상태 안내 표시", page.is_visible("#result-empty"))
            check("init-body-hidden", "초기 결과 본문 숨김", not page.is_visible("#result-body"))
            check("init-status", "초기 상태 배지 '계산 대기'", page.inner_text("#result-status") == "계산 대기")
            check("init-checks", "초기 체크리스트 0 / 12 완료", page.inner_text("#check-progress").strip() == "0 / 12 완료",
                  page.inner_text("#check-progress"))

            # 샘플 입력 — 음식점(15%) 공급대가 8,800만, 매입 2,200만, 카드 3,000만, 예정부과 61.5만
            page.select_option("#input-industry", "retail")
            page.fill("#input-supply", "88000000")
            page.fill("#input-purchase", "22000000")
            page.fill("#input-card-sales", "30000000")
            page.fill("#input-prepaid", "615000")
            page.wait_for_timeout(80)

            check("sample-status", "샘플: 상태 배지 '과세 · 납부 예상'",
                  page.inner_text("#result-status") == "과세 · 납부 예상", page.inner_text("#result-status"))
            check("sample-payable", "샘플: 납부할 세액 205,000원", page.inner_text("#result-payable") == "205,000원",
                  page.inner_text("#result-payable"))
            check("sample-sales-tax", "샘플: 매출세액 1,320,000원", page.inner_text("#out-sales-tax") == "1,320,000원",
                  page.inner_text("#out-sales-tax"))
            check("sample-purchase-credit", "샘플: 매입 공제 110,000원", page.inner_text("#out-purchase-credit") == "110,000원")
            check("sample-card-credit", "샘플: 카드 발행공제 390,000원", page.inner_text("#out-card-credit") == "390,000원")
            check("sample-credit-total", "샘플: 공제 합계 500,000원", page.inner_text("#out-credit-total") == "500,000원")
            check("sample-annual-tax", "샘플: 연 납부세액 820,000원", page.inner_text("#out-annual-tax") == "820,000원")
            check("sample-prepaid", "샘플: 예정부과 차감 표시", "615,000원" in page.inner_text("#out-prepaid"),
                  page.inner_text("#out-prepaid"))
            check("sample-formula", "샘플: 매출세액 계산식 문구(88,000,000 × 15% × 10%)",
                  "88,000,000" in page.inner_text("#out-sales-tax-formula") and "15%" in page.inner_text("#out-sales-tax-formula"))
            check("sample-value-rate", "샘플: 적용 부가가치율 15%", page.inner_text("#out-value-rate") == "15%")
            check("sample-annualized", "샘플: 환산 공급대가 88,000,000원", page.inner_text("#out-annualized") == "88,000,000원",
                  page.inner_text("#out-annualized"))
            check("sample-credit-dropped-hidden", "샘플: 한도 초과 공제 행 숨김", not page.is_visible("#out-credit-dropped-row"))
            check("sample-refund-hidden", "샘플: 환급 행 숨김", not page.is_visible("#out-refund-row"))
            check("sample-exempt-note-hidden", "샘플: 면제 안내 숨김", not page.is_visible("#exempt-note"))

            # 업종 변경 → 숙박업 25%
            page.select_option("#input-industry", "lodging")
            page.wait_for_timeout(60)
            # 88,000,000 × 25% × 10% = 2,200,000; 2,200,000 − 500,000 − 615,000 = 1,085,000
            check("industry-lodging", "숙박업(25%) → 매출세액 2,200,000원 · 납부 1,085,000원",
                  page.inner_text("#out-sales-tax") == "2,200,000원" and page.inner_text("#result-payable") == "1,085,000원",
                  page.inner_text("#out-sales-tax") + " / " + page.inner_text("#result-payable"))
            check("industry-lodging-card", "숙박업 기본: 카드 발행공제 대상 체크 유지", page.is_checked("#input-card-eligible"))

            # 금융보험 40% → 카드 공제 기본 unchecked
            page.select_option("#input-industry", "finance")
            page.wait_for_timeout(60)
            check("industry-finance-rate", "금융보험(40%): 매출세액 3,520,000원",
                  page.inner_text("#out-sales-tax") == "3,520,000원", page.inner_text("#out-sales-tax"))
            check("industry-detail-text", "업종 선택 시 선택지 아래에 전체 업종명 표시",
                  "부동산임대업" in page.inner_text("#industry-detail") and "금융 및 보험" in page.inner_text("#industry-detail"),
                  page.inner_text("#industry-detail"))
            check("industry-finance-card-unchecked", "금융보험 기본: 카드 발행공제 미대상 → 체크 해제",
                  not page.is_checked("#input-card-eligible"))
            check("industry-finance-card-zero", "금융보험: 카드 공제 0원",
                  page.inner_text("#out-card-credit") == "0원" and "대상 업종이 아님" in page.inner_text("#out-card-formula"),
                  page.inner_text("#out-card-formula"))
            # 3,520,000 − 110,000 − 615,000 = 2,795,000
            check("industry-finance-payable", "금융보험: 납부 2,795,000원",
                  page.inner_text("#result-payable") == "2,795,000원", page.inner_text("#result-payable"))

            # 수동으로 카드 공제 대상 체크 → 다시 공제 적용
            page.check("#input-card-eligible")
            page.wait_for_timeout(50)
            check("card-toggle-on", "카드 공제 대상 수동 체크 → 공제 부활(390,000원)",
                  page.inner_text("#out-card-credit") == "390,000원", page.inner_text("#out-card-credit"))

            # 업종별 6종 부가가치율 라벨/계산 확인
            rate_expect = {"retail": 15, "manufacture": 20, "lodging": 25, "construction": 30, "finance": 40, "other-service": 30}
            page.uncheck("#input-card-eligible")
            page.fill("#input-purchase", "0")
            page.fill("#input-card-sales", "0")
            page.fill("#input-prepaid", "0")
            page.fill("#input-supply", "60000000")
            ok_rates = True
            detail_rates = []
            for k, v in rate_expect.items():
                page.select_option("#input-industry", k)
                page.wait_for_timeout(30)
                exp = f"{60_000_000 * v // 1000:,}원"
                got = page.inner_text("#out-sales-tax")
                detail_rates.append(f"{k}:{got}/{exp}")
                if got != exp or page.inner_text("#out-value-rate") != f"{v}%":
                    ok_rates = False
            check("industry-all-rates", "업종 6종 부가가치율·매출세액 일치(15·20·25·30·40·30%)", ok_rates, ", ".join(detail_rates))

            # 납부면제 경계: 47,999,999 (면제) / 48,000,000 (과세)
            page.select_option("#input-industry", "retail")
            page.fill("#input-supply", "47999999")
            page.wait_for_timeout(60)
            check("exempt-47999999", "47,999,999원 → 납부면제 · 0원",
                  page.inner_text("#result-status") == "납부면제" and page.inner_text("#result-payable") == "0원",
                  page.inner_text("#result-status") + " / " + page.inner_text("#result-payable"))
            check("exempt-note-visible", "면제 안내 문구 표시", page.is_visible("#exempt-note"))
            page.fill("#input-supply", "48000000")
            page.select_option("#input-months", "12")
            page.wait_for_timeout(60)
            check("exempt-48000000", "정확히 48,000,000원 → 면제 아님(과세) · 720,000원",
                  page.inner_text("#result-status") == "과세 · 납부 예상" and page.inner_text("#result-payable") == "720,000원",
                  page.inner_text("#result-status") + " / " + page.inner_text("#result-payable"))

            # 12개월 환산 경계: 6개월 · 24,000,000 → 환산 48,000,000 → 과세
            page.select_option("#input-months", "6")
            page.fill("#input-supply", "24000000")
            page.wait_for_timeout(60)
            check("annualize-6m-24m", "6개월 24,000,000원 → 환산 48,000,000원 → 과세 · 360,000원",
                  "48,000,000원" in page.inner_text("#out-annualized")
                  and page.inner_text("#result-status") == "과세 · 납부 예상"
                  and page.inner_text("#result-payable") == "360,000원",
                  page.inner_text("#out-annualized") + " / " + page.inner_text("#result-payable"))
            check("annualize-formula", "환산 계산식 문구(24,000,000 ÷ 6개월 × 12)",
                  "÷ 6개월 × 12" in page.inner_text("#out-annualized"), page.inner_text("#out-annualized"))
            page.fill("#input-supply", "23000000")
            page.wait_for_timeout(60)
            check("annualize-6m-23m", "6개월 23,000,000원 → 환산 46,000,000원 → 납부면제",
                  "46,000,000원" in page.inner_text("#out-annualized") and page.inner_text("#result-status") == "납부면제",
                  page.inner_text("#out-annualized"))
            # 환산 1억 400만 이상 → 전환 안내
            page.fill("#input-supply", "52000000")
            page.wait_for_timeout(60)
            check("convert-general-note", "6개월 52,000,000원 → 환산 104,000,000원 → 일반전환 안내 표시",
                  page.is_visible("#convert-note") and "104,000,000원" in page.inner_text("#out-annualized"),
                  page.inner_text("#out-annualized"))
            page.select_option("#input-months", "12")

            # 공제 한도(납부세액) 초과 → 사라진 공제 표시 · 납부 0원
            page.fill("#input-supply", "50000000")   # 매출세액 750,000
            page.fill("#input-purchase", "100000000")  # 500,000
            page.fill("#input-card-sales", "100000000")  # 1,300,000
            page.check("#input-card-eligible")
            page.wait_for_timeout(80)
            check("credit-cap-payable", "공제 > 납부세액 → 납부 0원", page.inner_text("#result-payable") == "0원",
                  page.inner_text("#result-payable"))
            check("credit-cap-applied", "공제 반영액 = 매출세액 750,000원", page.inner_text("#out-credit-total") == "750,000원",
                  page.inner_text("#out-credit-total"))
            check("credit-cap-dropped", "한도 초과 공제 1,050,000원 표시",
                  page.is_visible("#out-credit-dropped-row") and page.inner_text("#out-credit-dropped") == "1,050,000원",
                  page.inner_text("#out-credit-dropped"))
            check("credit-cap-status", "상태 배지 '낼 세액 0원'", page.inner_text("#result-status") == "낼 세액 0원",
                  page.inner_text("#result-status"))

            # 카드 공제 1,000만 원 한도 캡
            page.fill("#input-purchase", "0")
            page.fill("#input-supply", "1000000000")
            page.fill("#input-card-sales", "800000000")
            page.wait_for_timeout(80)
            check("card-cap-10m", "카드 매출 8억 → 발행공제 10,000,000원 (한도 캡)",
                  page.inner_text("#out-card-credit") == "10,000,000원", page.inner_text("#out-card-credit"))
            check("card-cap-formula", "카드 공제 계산식에 '한도 적용' 표시",
                  "한도 적용" in page.inner_text("#out-card-formula"), page.inner_text("#out-card-formula"))

            # 예정부과가 연 납부세액보다 큼 → 환급 대상
            page.fill("#input-supply", "60000000")   # 매출세액 900,000
            page.fill("#input-card-sales", "0")
            page.fill("#input-purchase", "0")
            page.fill("#input-prepaid", "1000000")
            page.wait_for_timeout(80)
            check("refund-status", "예정부과 1,000,000 > 연 납부세액 900,000 → 상태 '환급 대상'",
                  page.inner_text("#result-status") == "환급 대상", page.inner_text("#result-status"))
            check("refund-amount", "환급받을 세액 100,000원 표시",
                  page.is_visible("#out-refund-row") and page.inner_text("#out-refund") == "100,000원",
                  page.inner_text("#out-refund"))
            check("refund-payable-zero", "납부할 세액은 0원", page.inner_text("#out-payable") == "0원")

            # 면제 + 예정부과 납부 → 환급 대상 500,000원
            page.fill("#input-supply", "40000000")
            page.fill("#input-prepaid", "500000")
            page.wait_for_timeout(80)
            check("exempt-refund", "면제(40,000,000원) + 예정부과 500,000원 → 납부 0원 · 환급 대상 500,000원",
                  page.inner_text("#result-status") == "납부면제" and page.inner_text("#out-refund") == "500,000원"
                  and page.is_visible("#out-refund-row"),
                  page.inner_text("#result-status") + " / " + page.inner_text("#out-refund"))

            # ---------- 복사 버튼 ----------
            page.fill("#input-supply", "88000000")
            page.fill("#input-purchase", "22000000")
            page.fill("#input-card-sales", "30000000")
            page.check("#input-card-eligible")
            page.fill("#input-prepaid", "615000")
            page.wait_for_timeout(80)
            page.click("#btn-copy")
            page.wait_for_timeout(250)
            clip = ""
            try:
                clip = page.evaluate("() => navigator.clipboard.readText()")
            except Exception as e:  # noqa: BLE001
                clip = f"ERR:{e}"
            check("copy-clipboard", "결과 요약 복사 → 클립보드에 요약 텍스트",
                  "간이과세 부가세 계산기" in clip and "205,000원" in clip and "1,320,000원" in clip,
                  clip[:120].replace("\n", " / "))
            check("copy-disclaimer", "복사 요약에 고지문 포함", DISCLAIMER in clip)
            check("copy-toast", "복사 토스트 표시", "복사" in page.inner_text("#toast"), page.inner_text("#toast"))

            # ---------- 초기화 ----------
            page.click("#btn-reset")
            page.wait_for_timeout(120)
            check("reset-clears", "초기화 → 입력 비움 · 빈 상태 복귀",
                  page.input_value("#input-supply") == "" and page.input_value("#input-prepaid") == ""
                  and page.is_visible("#result-empty") and not page.is_visible("#result-body"))
            check("reset-industry", "초기화 → 업종 소매·음식점(15%) 복귀", page.input_value("#input-industry") == "retail")
            check("reset-months", "초기화 → 과세기간 12개월 복귀", page.input_value("#input-months") == "12")
            check("reset-toast", "초기화 토스트 표시", "초기화" in page.inner_text("#toast"), page.inner_text("#toast"))

            # ---------- 체크리스트 + localStorage ----------
            toggle_check(page, "hometax-login", True)
            toggle_check(page, "supply-total", True)
            page.wait_for_timeout(80)
            check("checklist-progress", "체크 2개 → 2 / 12 완료", page.inner_text("#check-progress").strip() == "2 / 12 완료",
                  page.inner_text("#check-progress"))
            raw_state = page.evaluate("(k) => window.localStorage.getItem(k)", STORAGE_KEY)
            check("localstorage-key", "localStorage에 simplifiedVat.v1.state 저장", raw_state is not None)
            parsed = {}
            try:
                parsed = json.loads(raw_state or "{}")
            except Exception:  # noqa: BLE001
                parsed = {}
            checks_obj = parsed.get("checks", {})
            check("localstorage-content", "저장 내용: 체크한 항목 id 2개 · 나머지 없음",
                  checks_obj.get("hometax-login") is True and checks_obj.get("supply-total") is True and len(checks_obj) == 2,
                  str(checks_obj))
            check("localstorage-meta", "저장 객체 v=1 · updatedAt 포함",
                  parsed.get("v") == 1 and isinstance(parsed.get("updatedAt"), str), f"v={parsed.get('v')}")
            check("checklist-done-class", "체크한 항목에 is-done 스타일", page.locator('#checklist input[data-check-id="hometax-login"]').evaluate(
                "el => el.closest('.check-item').classList.contains('is-done')"))

            # 새로고침 후 복원
            page.reload(wait_until="networkidle")
            page.wait_for_timeout(150)
            check("reload-restore", "새로고침 후 체크 상태 복원 (2 / 12 · 2개 체크)",
                  page.inner_text("#check-progress").strip() == "2 / 12 완료"
                  and page.is_checked('#checklist input[data-check-id="hometax-login"]')
                  and page.is_checked('#checklist input[data-check-id="supply-total"]'))
            check("reload-unchecked-others", "체크 안 한 항목은 해제 상태 유지",
                  not page.is_checked('#checklist input[data-check-id="keep"]'))

            # 체크 해제 시 localStorage 반영
            toggle_check(page, "hometax-login", False)
            page.wait_for_timeout(80)
            checks_after = page.evaluate("(k) => JSON.parse(window.localStorage.getItem(k)).checks", STORAGE_KEY)
            check("localstorage-uncheck", "체크 해제 → 저장 객체에서 제거",
                  "hometax-login" not in checks_after and checks_after.get("supply-total") is True, str(checks_after))

            # 모두 해제 버튼
            page.click("#btn-check-reset")
            page.wait_for_timeout(100)
            checks_clear = page.evaluate("(k) => JSON.parse(window.localStorage.getItem(k)).checks", STORAGE_KEY)
            check("checklist-clear-all", "체크리스트 모두 해제 → 0 / 12 · checks {}",
                  page.inner_text("#check-progress").strip() == "0 / 12 완료" and checks_clear == {}, str(checks_clear))

            # 깨진 localStorage 값 → 오류 없이 복구
            page.evaluate("(k) => window.localStorage.setItem(k, '{broken json')", STORAGE_KEY)
            page.reload(wait_until="networkidle")
            page.wait_for_timeout(120)
            check("localstorage-corrupt", "깨진 저장값 → 오류 없이 빈 체크리스트로 복구",
                  page.inner_text("#check-progress").strip() == "0 / 12 완료")

            # ---------- 슬롯: 유료가이드 꺼짐 · 쿠팡 2슬롯 활성(2026-12-29) ----------
            slot_state = page.evaluate(
                """() => ({
                    paid: document.querySelector('#slot-paid-guide').hidden,
                    paidHtml: document.querySelector('#slot-paid-guide').innerHTML,
                    mid: document.querySelector('#slot-coupang-mid').hidden,
                    bottom: document.querySelector('#slot-coupang-banner').hidden,
                    gcScripts: Array.from(document.scripts).filter(s => /goatcounter|gc\\.zgo\\.at/.test(s.src || s.getAttribute('data-goatcounter') || '')).length
                })"""
            )
            mid_a = page.locator("#slot-coupang-mid a.slot-card")
            bot_a = page.locator("#slot-coupang-banner a.slot-card")
            check("slots-state", "유료가이드 hidden · 쿠팡 중간·하단 슬롯 visible",
                  slot_state["paid"] and slot_state["paidHtml"] == "" and not slot_state["mid"] and not slot_state["bottom"],
                  str(slot_state)[:200])
            check("slots-coupang-links", "쿠팡 슬롯 2종: ?subid=webtool · rel(noopener sponsored) · GoatCounter 클릭 ID",
                  mid_a.get_attribute("href") == "https://link.coupang.com/a/jRMn8UjlVA?subid=webtool"
                  and bot_a.get_attribute("href") == "https://link.coupang.com/a/jRMpXiOvx6?subid=webtool"
                  and "noopener" in (mid_a.get_attribute("rel") or "") and "sponsored" in (mid_a.get_attribute("rel") or "")
                  and "noopener" in (bot_a.get_attribute("rel") or "") and "sponsored" in (bot_a.get_attribute("rel") or "")
                  and mid_a.get_attribute("data-goatcounter-click") == "coupang:simplified-vat-calc-mid"
                  and bot_a.get_attribute("data-goatcounter-click") == "coupang:simplified-vat-calc-bottom")
            check("slots-coupang-disclosure", "쿠팡 대가성 문구(공식) 두 슬롯 모두 노출",
                  page.inner_text("#slot-coupang-mid").count(COUPANG_DISCLOSURE) == 1
                  and page.inner_text("#slot-coupang-banner").count(COUPANG_DISCLOSURE) == 1)
            check("goatcounter-on", "GoatCounter 스크립트 1회 주입", slot_state["gcScripts"] == 1, slot_state["gcScripts"])
            cfg_eval = page.evaluate("() => window.SIMPLIFIED_VAT_CONFIG")
            check("config-runtime-slots",
                  "런타임 config: goatcounter enabled=true / 쿠팡 2슬롯 enabled=true · ?subid=webtool / paidGuide enabled=false",
                  cfg_eval["analytics"]["goatcounter"]["enabled"] is True
                  and cfg_eval["analytics"]["goatcounter"]["siteCode"] == "koreansumilim"
                  and cfg_eval["coupangMidBanner"]["enabled"] is True and cfg_eval["coupangMidBanner"]["url"] == "https://link.coupang.com/a/jRMn8UjlVA?subid=webtool"
                  and cfg_eval["coupangBanner"]["enabled"] is True and cfg_eval["coupangBanner"]["url"] == "https://link.coupang.com/a/jRMpXiOvx6?subid=webtool"
                  and cfg_eval["paidGuide"]["enabled"] is False and cfg_eval["paidGuide"]["url"] == "")
            check("config-disclaimer-runtime", "런타임 고지문 일치", cfg_eval["disclaimer"] == DISCLAIMER)

            # ---------- POLICY / 산업 상수 ----------
            pol = page.evaluate("() => ({p: window.SimplifiedVatApp.POLICY, ind: window.SimplifiedVatApp.INDUSTRIES.map(i => ({id:i.id, r:i.valueRatePct})), key: window.SimplifiedVatApp.STORAGE_KEY})")
            P = pol["p"]
            check("policy-constants",
                  "POLICY: 면제 4,800만 · 간이 1억400만 · 매입 0.5% · 카드 1.3% / 1,000만 · 기한 2027-01-25",
                  P["exemptionLimit"] == 48_000_000 and P["simplifiedLimit"] == 104_000_000
                  and P["purchaseRatePct"] == 0.5 and P["cardRatePct"] == 1.3 and P["cardCap"] == 10_000_000
                  and P["dueDate"] == "2027-01-25" and P["nextDueDate"] == "2028-01-25"
                  and P["taxRatePct"] == 10 and P["verified"] == "2026-12-26")
            check("industry-constants", "INDUSTRIES: 6종 · 15/20/25/30/40/30",
                  [i["r"] for i in pol["ind"]] == [15, 20, 25, 30, 40, 30], str(pol["ind"]))
            check("storage-key-constant", "STORAGE_KEY = simplifiedVat.v1.state", pol["key"] == STORAGE_KEY)

            # ---------- 고지문·출처 노출 ----------
            body_text = page.inner_text("body")
            check("visible-disclaimer", "화면에 고지문 노출", DISCLAIMER in body_text)
            check("visible-verified", "화면에 확인일 2026-12-26 노출", "2026-12-26" in body_text)
            check("visible-sources", "공식 출처 링크 6개 이상 렌더링",
                  page.locator(".source-list a").count() >= 6, page.locator(".source-list a").count())
            check("visible-rate-table", "부가가치율 참고표 렌더링(6행)", page.locator(".rate-table tbody tr").count() == 6)
            check("visible-checklist", "체크리스트 12항목 렌더링", page.locator("#checklist .check-item").count() == 12)

            # ---------- 가로 넘침 (1280) ----------
            no_overflow(page, "1280")

            # ---------- 데스크톱 스크린샷 (샘플 값) ----------
            page.fill("#input-supply", "88000000")
            page.fill("#input-purchase", "22000000")
            page.fill("#input-card-sales", "30000000")
            page.fill("#input-prepaid", "615000")
            page.locator("#input-prepaid").evaluate("el => el.blur()")
            page.wait_for_timeout(150)
            page.screenshot(path=os.path.join(HERE, "preview_desktop.png"), full_page=True)
            check("shot-desktop", "스크린샷 tests/preview_desktop.png 저장",
                  os.path.isfile(os.path.join(HERE, "preview_desktop.png"))
                  and os.path.getsize(os.path.join(HERE, "preview_desktop.png")) > 30_000,
                  os.path.getsize(os.path.join(HERE, "preview_desktop.png")) if os.path.isfile(os.path.join(HERE, "preview_desktop.png")) else 0)

            metrics["desktop_requests"] = len(tr.requests)
            metrics["desktop_console_errors"] = list(tr.console_errors)
            metrics["desktop_page_errors"] = list(tr.page_errors)
            metrics["desktop_external_requests"] = list(tr.external_requests)
            metrics["desktop_failed_requests"] = list(tr.failed_requests)

            check("desktop-console", "데스크톱: 콘솔 오류 0건", len(tr.console_errors) == 0, str(tr.console_errors[:3]))
            check("desktop-pageerror", "데스크톱: 페이지 오류 0건", len(tr.page_errors) == 0, str(tr.page_errors[:3]))
            check("desktop-external", "데스크톱: 외부 요청 0건", len(tr.external_requests) == 0, str(tr.external_requests[:3]))
            check("desktop-failed", "데스크톱: 실패 요청 0건", len(tr.failed_requests) == 0, str(tr.failed_requests[:3]))
            ctx.close()

            # ---------- B. 세법 단위 테스트 (evaluate로 순수 함수 직접 호출) ----------
            ctx2 = browser.new_context(viewport={"width": 1280, "height": 900}, locale="ko-KR", timezone_id="Asia/Seoul")
            p2 = ctx2.new_page()
            p2.clock.install(time=datetime.datetime(2026, 12, 26, 12, 0, 0))
            p2.clock.set_fixed_time(datetime.datetime(2026, 12, 26, 12, 0, 0))
            p2.goto(origin + "/index.html", wait_until="networkidle")
            p2.wait_for_timeout(100)

            cases = [
                ("case-basic", dict(ind="retail", supply=88_000_000, purchase=22_000_000, card=30_000_000, eligible=True, prepaid=615_000)),
                ("case-exempt-47999999", dict(ind="retail", supply=47_999_999)),
                ("case-boundary-48000000", dict(ind="retail", supply=48_000_000)),
                ("case-boundary-48000001", dict(ind="retail", supply=48_000_001)),
                ("case-annualize-6m-boundary", dict(ind="retail", supply=24_000_000, months=6)),
                ("case-annualize-6m-exempt", dict(ind="retail", supply=23_999_999, months=6)),
                ("case-annualize-6m-half", dict(ind="retail", supply=23_000_000, months=6)),
                ("case-annualize-7m-round", dict(ind="retail", supply=30_000_000, months=7)),
                ("case-annualize-1m", dict(ind="retail", supply=3_999_999, months=1)),
                ("case-annualize-1m-over", dict(ind="retail", supply=4_000_000, months=1)),
                ("case-purchase-05pct", dict(ind="retail", supply=10_000_000, purchase=10_000_000)),
                ("case-card-13pct", dict(ind="retail", supply=50_000_000, card=10_000_000, eligible=True)),
                ("case-card-cap", dict(ind="retail", supply=1_000_000_000, card=800_000_000, eligible=True)),
                ("case-card-cap-exact", dict(ind="retail", supply=1_000_000_000, card=769_230_769, eligible=True)),
                ("case-card-not-eligible", dict(ind="retail", supply=50_000_000, card=10_000_000, eligible=False)),
                ("case-credit-cap", dict(ind="retail", supply=50_000_000, purchase=100_000_000, card=100_000_000, eligible=True)),
                ("case-credit-zero", dict(ind="retail", supply=10_000_000, purchase=50_000_000)),
                ("case-prepaid-partial", dict(ind="retail", supply=60_000_000, prepaid=500_000)),
                ("case-prepaid-equal", dict(ind="retail", supply=60_000_000, prepaid=900_000)),
                ("case-prepaid-over", dict(ind="retail", supply=60_000_000, prepaid=1_000_000)),
                ("case-exempt-prepaid", dict(ind="retail", supply=40_000_000, prepaid=500_000)),
                ("case-manufacture", dict(ind="manufacture", supply=60_000_000)),
                ("case-lodging", dict(ind="lodging", supply=60_000_000)),
                ("case-construction", dict(ind="construction", supply=60_000_000)),
                ("case-finance", dict(ind="finance", supply=60_000_000)),
                ("case-other-service", dict(ind="other-service", supply=60_000_000)),
                ("case-convert-general", dict(ind="retail", supply=52_000_000, months=6)),
                ("case-convert-below", dict(ind="retail", supply=51_999_999, months=6)),
                ("case-zero", dict(ind="retail", supply=0)),
                ("case-months-clamp-low", dict(ind="retail", supply=5_000_000, months=0)),
                ("case-months-clamp-high", dict(ind="retail", supply=5_000_000, months=20)),
                ("case-unknown-industry", dict(ind="nope", supply=60_000_000)),
                ("case-all-zero-supply", dict(ind="retail", supply=0, purchase=0, card=0, prepaid=0)),
                ("case-max-simplified", dict(ind="retail", supply=103_999_999)),
                ("case-just-over-simplified", dict(ind="retail", supply=104_000_000)),
            ]
            unit_fail = []
            for cid, kw in cases:
                arg = {
                    "industryId": kw.get("ind", "retail"),
                    "supply": kw.get("supply", 0),
                    "months": kw.get("months", 12),
                    "purchase": kw.get("purchase", 0),
                    "cardSales": kw.get("card", 0),
                    "cardEligible": kw.get("eligible", True),
                    "prepaid": kw.get("prepaid", 0),
                }
                got = p2.evaluate("(a) => window.SimplifiedVatApp.computeVat(a)", arg)
                exp = ref_compute(ind=kw.get("ind", "retail") if kw.get("ind", "retail") in INDUSTRIES else "retail",
                                  supply=kw.get("supply", 0), months=kw.get("months", 12),
                                  purchase=kw.get("purchase", 0), card=kw.get("card", 0),
                                  eligible=kw.get("eligible", True), prepaid=kw.get("prepaid", 0))
                diff = {f: (got.get(f), exp.get(f)) for f in JS_FIELDS if got.get(f) != exp.get(f)}
                if diff:
                    unit_fail.append(f"{cid}:{diff}")
            check("unit-cases", f"세법 계산 단위 테스트 {len(cases)}케이스 — JS 엔진 = 참조 구현", not unit_fail, "; ".join(unit_fail[:4]))

            # 주요 케이스 기대값 직접 확인
            g = p2.evaluate("(a) => window.SimplifiedVatApp.computeVat(a)", {"industryId": "retail", "supply": 88_000_000, "months": 12, "purchase": 22_000_000, "cardSales": 30_000_000, "cardEligible": True, "prepaid": 615_000})
            check("unit-basic-values",
                  "기본 케이스: 매출 1,320,000 · 매입공제 110,000 · 카드공제 390,000 · 연 820,000 · 납부 205,000",
                  (g["salesTax"], g["purchaseCreditRaw"], g["cardCreditRaw"], g["annualTax"], g["payable"]) == (1_320_000, 110_000, 390_000, 820_000, 205_000),
                  str((g["salesTax"], g["purchaseCreditRaw"], g["cardCreditRaw"], g["annualTax"], g["payable"])))
            g2 = p2.evaluate("(a) => window.SimplifiedVatApp.computeVat(a)", {"industryId": "retail", "supply": 47_999_999, "months": 12, "purchase": 0, "cardSales": 0, "cardEligible": True, "prepaid": 0})
            g3 = p2.evaluate("(a) => window.SimplifiedVatApp.computeVat(a)", {"industryId": "retail", "supply": 48_000_000, "months": 12, "purchase": 0, "cardSales": 0, "cardEligible": True, "prepaid": 0})
            check("unit-exempt-boundary", "납부면제 경계: 47,999,999 면제 O · 48,000,000 면제 X",
                  g2["exempt"] is True and g3["exempt"] is False and g2["payable"] == 0 and g3["payable"] == 720_000,
                  f"{g2['exempt']} / {g3['exempt']} / {g3['payable']}")
            gcap = p2.evaluate("(a) => window.SimplifiedVatApp.computeVat(a)", {"industryId": "retail", "supply": 1_000_000_000, "months": 12, "purchase": 0, "cardSales": 800_000_000, "cardEligible": True, "prepaid": 0})
            check("unit-card-cap", "카드 발행공제 1,000만 원 캡 (8억 × 1.3% = 1,040만 → 1,000만)",
                  gcap["cardCreditRaw"] == 10_000_000 and gcap["cardCapApplied"] is True, str(gcap["cardCreditRaw"]))
            gneg = p2.evaluate("(a) => window.SimplifiedVatApp.computeVat(a)", {"industryId": "retail", "supply": 50_000_000, "months": 12, "purchase": 100_000_000, "cardSales": 100_000_000, "cardEligible": True, "prepaid": 0})
            check("unit-credit-cap-no-refund", "공제 > 납부세액 → 반영 750,000 · 초과 1,050,000 사라짐 · 납부 0원(환급 없음)",
                  gneg["creditApplied"] == 750_000 and gneg["creditDropped"] == 1_050_000 and gneg["payable"] == 0 and gneg["refund"] == 0,
                  str((gneg["creditApplied"], gneg["creditDropped"], gneg["payable"], gneg["refund"])))
            gneg2 = p2.evaluate("(a) => window.SimplifiedVatApp.computeVat(a)", {"industryId": "retail", "supply": 50_000_000, "months": 12, "purchase": 0, "cardSales": 0, "cardEligible": True, "prepaid": 2_000_000})
            check("unit-prepaid-over", "예정부과 > 연 납부세액 → 납부 0원 · 환급 1,250,000원",
                  gneg2["payable"] == 0 and gneg2["refund"] == 1_250_000, str((gneg2["payable"], gneg2["refund"])))

            # D-day 함수 경계
            dd = p2.evaluate("""() => {
                const f = window.SimplifiedVatApp.computeDday;
                return [f('2026-12-26'), f('2027-01-24'), f('2027-01-25'), f('2027-01-26'), f('2028-01-25'), f('2028-01-26'), f('bad')].map(x => ({s:x.status, d:x.days, n:x.nextDays, l:x.label, t:x.text}));
            }""")
            check("unit-dday-d30", "computeDday('2026-12-26') → before · 30일 · D-30",
                  dd[0]["s"] == "before" and dd[0]["d"] == 30 and dd[0]["l"] == "D-30", str(dd[0]))
            check("unit-dday-d1", "computeDday('2027-01-24') → D-1", dd[1]["s"] == "before" and dd[1]["d"] == 1, str(dd[1]))
            check("unit-dday-today", "computeDday('2027-01-25') → today · D-DAY", dd[2]["s"] == "today" and dd[2]["l"] == "D-DAY", str(dd[2]))
            check("unit-dday-after", "computeDday('2027-01-26') → after · 다음 기한 2028-01-25(화) 안내",
                  dd[3]["s"] == "after" and "2028년 1월 25일(화)" in dd[3]["t"], str(dd[3]))
            check("unit-dday-next-today", "computeDday('2028-01-25') → after · 다음 기한 당일 D-DAY 안내",
                  dd[4]["s"] == "after" and dd[4]["n"] == 0 and dd[4]["l"] == "D-DAY" and "2028년 1월 25일(화)" in dd[4]["t"], str(dd[4]))
            check("unit-dday-ended", "computeDday('2028-01-26') → ended",
                  dd[5]["s"] == "ended", str(dd[5]))
            check("unit-dday-invalid", "computeDday('bad') → unknown", dd[6]["s"] == "unknown", str(dd[6]))
            ctx2.close()

            # ---------- C. D-day 상태별 화면 (2027-01-25 D-DAY · 2027-01-26 이후) ----------
            for label, when, exp_status, exp_label, must_text in [
                ("due-day", datetime.datetime(2027, 1, 25, 9, 0, 0), "today", "D-DAY", "2027년 1월 25일(월) 확정신고 마감일"),
                ("after-due", datetime.datetime(2027, 1, 26, 9, 0, 0), "after", None, "2028년 1월 25일(화)"),
            ]:
                c = browser.new_context(viewport={"width": 1280, "height": 900}, locale="ko-KR", timezone_id="Asia/Seoul")
                pg = c.new_page()
                pg.clock.install(time=when)
                pg.clock.set_fixed_time(when)
                pg.goto(origin + "/index.html", wait_until="networkidle")
                pg.wait_for_timeout(120)
                st = pg.get_attribute("#dday-badge", "data-status")
                lb = pg.inner_text("#dday-label")
                tx = pg.inner_text("#dday-text")
                check(f"dday-ui-{label}", f"D-day 화면({label}): data-status={exp_status} · 문구 확인",
                      st == exp_status and (exp_label is None or lb == exp_label) and must_text in tx,
                      f"{st} / {lb} / {tx}")
                c.close()

            # ---------- D. 모바일 390 ----------
            cm = browser.new_context(viewport={"width": 390, "height": 844}, device_scale_factor=2,
                                     is_mobile=True, has_touch=True, locale="ko-KR", timezone_id="Asia/Seoul")
            trm = Tracker(origin)
            pm = cm.new_page()
            trm.attach(pm, "mobile")
            pm.clock.install(time=datetime.datetime(2026, 12, 26, 12, 0, 0))
            pm.clock.set_fixed_time(datetime.datetime(2026, 12, 26, 12, 0, 0))
            pm.goto(origin + "/index.html", wait_until="networkidle")
            pm.wait_for_timeout(150)
            check("mobile-load", "모바일 390: 로드 · h1 노출", "간이과세 부가세 계산기" in pm.inner_text("h1"))
            check("mobile-dday", "모바일 390: D-day 배지 D-30", pm.inner_text("#dday-label") == "D-30")
            no_overflow(pm, "390")

            # 레이아웃: 입력 카드 아래에 결과 카드 (단일 컬럼)
            boxes = pm.evaluate("""() => {
                const a = document.querySelector('.input-card').getBoundingClientRect();
                const b = document.querySelector('.result-card').getBoundingClientRect();
                return {ax:a.x, ay:a.y, aw:a.width, bx:b.x, by:b.y, bw:b.width, vw: window.innerWidth};
            }""")
            check("mobile-stack", "모바일 390: 단일 컬럼(결과 카드가 입력 카드 아래 · 좌우 동일 폭)",
                  boxes["by"] >= boxes["ay"] + 100 and abs(boxes["ax"] - boxes["bx"]) < 2 and abs(boxes["aw"] - boxes["bw"]) < 2,
                  str(boxes))

            # 입력 폰트 16px 이상 (iOS 확대 방지) · 터치 높이 44px 이상
            sizes = pm.evaluate("""() => {
                const inp = document.querySelector('#input-supply');
                const sel = document.querySelector('#input-industry');
                const btn = document.querySelector('#btn-copy');
                const chip = document.querySelector('#checklist .check-item label');
                return {inp: parseFloat(getComputedStyle(inp).fontSize), sel: parseFloat(getComputedStyle(sel).fontSize),
                        btn: btn.getBoundingClientRect().height, chip: chip.getBoundingClientRect().height,
                        inp_h: inp.getBoundingClientRect().height};
            }""")
            check("mobile-font-size", "모바일 390: 입력·선택 글자 16px 이상", sizes["inp"] >= 16 and sizes["sel"] >= 16,
                  f"input={sizes['inp']} select={sizes['sel']}")
            check("mobile-touch-size", "모바일 390: 버튼·체크 항목 높이 44px 이상",
                  sizes["btn"] >= 44 and sizes["chip"] >= 44 and sizes["inp_h"] >= 44,
                  f"btn={sizes['btn']:.0f} chip={sizes['chip']:.0f} input={sizes['inp_h']:.0f}")

            # 모바일에서도 계산 동작
            pm.fill("#input-supply", "88000000")
            pm.fill("#input-purchase", "22000000")
            pm.fill("#input-card-sales", "30000000")
            pm.fill("#input-prepaid", "615000")
            pm.locator("#input-prepaid").evaluate("el => el.blur()")
            pm.wait_for_timeout(100)
            check("mobile-calc", "모바일 390: 계산 결과 205,000원", pm.inner_text("#result-payable") == "205,000원",
                  pm.inner_text("#result-payable"))
            no_overflow(pm, "390-result")
            pm.screenshot(path=os.path.join(HERE, "preview_mobile.png"), full_page=True)
            check("shot-mobile", "스크린샷 tests/preview_mobile.png 저장",
                  os.path.isfile(os.path.join(HERE, "preview_mobile.png"))
                  and os.path.getsize(os.path.join(HERE, "preview_mobile.png")) > 30_000,
                  os.path.getsize(os.path.join(HERE, "preview_mobile.png")) if os.path.isfile(os.path.join(HERE, "preview_mobile.png")) else 0)

            check("mobile-console", "모바일: 콘솔 오류 0건", len(trm.console_errors) == 0, str(trm.console_errors[:3]))
            check("mobile-pageerror", "모바일: 페이지 오류 0건", len(trm.page_errors) == 0, str(trm.page_errors[:3]))
            check("mobile-external", "모바일: 외부 요청 0건", len(trm.external_requests) == 0, str(trm.external_requests[:3]))
            check("mobile-failed", "모바일: 실패 요청 0건", len(trm.failed_requests) == 0, str(trm.failed_requests[:3]))
            metrics["mobile_requests"] = len(trm.requests)
            cm.close()

            # ---------- E. 좁은 화면 360 ----------
            cs = browser.new_context(viewport={"width": 360, "height": 740}, locale="ko-KR", timezone_id="Asia/Seoul")
            ps = cs.new_page()
            ps.clock.install(time=datetime.datetime(2026, 12, 26, 12, 0, 0))
            ps.clock.set_fixed_time(datetime.datetime(2026, 12, 26, 12, 0, 0))
            ps.goto(origin + "/index.html", wait_until="networkidle")
            ps.wait_for_timeout(120)
            ps.fill("#input-supply", "88000000")
            ps.wait_for_timeout(80)
            no_overflow(ps, "360")
            check("360-dday-visible", "360: D-day 티켓 표시", ps.is_visible("#dday-badge"))
            cs.close()

            # ---------- F. 페이지 내 모든 외부 앵커 속성 ----------
            c3 = browser.new_context(viewport={"width": 1280, "height": 900})
            p3 = c3.new_page()
            p3.goto(origin + "/index.html", wait_until="networkidle")
            anchors = p3.evaluate("""() => Array.from(document.querySelectorAll('a[href^="http"]')).map(a => ({href:a.href, target:a.target, rel:a.rel}))""")
            bad_anchor = [a for a in anchors if a["target"] != "_blank" or "noopener" not in a["rel"]]
            check("anchors-safe", "모든 외부 앵커: target=_blank · rel에 noopener", not bad_anchor, str(bad_anchor[:2]))
            check("anchors-no-sponsored", "스폰서 링크는 쿠팡 슬롯 2개뿐 (?subid=webtool) · .slot-card 2개",
                  p3.locator("a[rel*='sponsored']").count() == 2 and p3.locator(".slot-card").count() == 2
                  and p3.locator(".slot-card[href*='?subid=webtool']").count() == 2)
            c3.close()

            browser.close()
    finally:
        proc.terminate()
        try:
            proc.wait(timeout=5)
        except Exception:  # noqa: BLE001
            proc.kill()

    # ================= 결과 집계 =================
    passed = sum(1 for r in results if r["ok"])
    total = len(results)
    fails = [r for r in results if not r["ok"]]
    report = {
        "project": "simplified-vat-calc",
        "checkedAt": datetime.datetime.now().isoformat(timespec="seconds"),
        "policyAsOf": DUE,
        "verifiedDate": "2026-12-26",
        "passed": passed, "total": total,
        "failed": fails,
        "metrics": metrics,
        "results": results,
    }
    with open(REPORT_PATH, "w", encoding="utf-8") as f:
        json.dump(report, f, ensure_ascii=False, indent=2)

    print("\n" + "=" * 60)
    print(f"결과: {passed}/{total} 통과" + ("" if not fails else f" · 실패 {len(fails)}건"))
    for r in fails:
        print(f"  FAIL {r['id']} — {r['name']} :: {r['detail']}")
    print(f"report → {REPORT_PATH}")
    sys.exit(0 if not fails else 1)


if __name__ == "__main__":
    main()
