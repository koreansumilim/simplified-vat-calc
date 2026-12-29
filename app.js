/* ==========================================================================
   간이과세 부가세 계산기 · 간이부가세 노트
   순수 브라우저 계산 · 외부 요청 없음 · 2026년 귀속 / 2027-01-25 확정신고 기준
   ========================================================================== */
(function () {
  'use strict';

  var CFG = window.SIMPLIFIED_VAT_CONFIG || {};

  /* --------------------------------------------------------------------------
     POLICY — 2026년 귀속 간이과세자 부가가치세 확정신고 (확인일 2026-12-26)
     · 부가가치세법 제61조·시행령 제109조① : 간이과세 기준 직전연도 공급대가 1억 400만 원 미만
       (부동산임대업·과세유흥장소는 4,800만 원 미만)
     · 부가가치세법 제63조②·시행령 제111조② : 납부세액 = 공급대가 × 업종별 부가가치율 × 10%
       (2021.7.1. 이후 공급분부터 15·20·25·30·40%)
     · 부가가치세법 제63조③ : 매입세금계산서등 수취세액공제 = 매입 공급대가 × 0.5%
     · 부가가치세법 제46조①·시행령 제73조① : 신용카드매출전표등 발행세액공제
       2026.12.31.까지 공급분 1.3% · 연 1,000만 원 한도
       (법률 제22149호, 2026.12.22. 공포 → 2027.12.31.까지 1년 연장)
     · 부가가치세법 제63조⑥ : 공제세액 합계가 납부세액을 넘으면 초과분은 없는 것으로 본다(환급 없음)
     · 부가가치세법 제66조·제67조 : 7월 예정부과세액은 확정신고 시 차감, 기한 다음 해 1.25.
       신고서(별지 제44호서식) ㉮−㉯−㉰−㉱−㉲+㉳ 결과가 음수면 '환급받을 세액'
     · 부가가치세법 제69조①·③ : 해당 과세기간 공급대가 합계 4,800만 원 미만이면 납부의무 면제.
       신규 개업·휴업·폐업·유형 전환은 12개월로 환산(1개월 미만 끝수는 1개월)
     -------------------------------------------------------------------------- */
  var POLICY = {
    taxYear: 2026,
    verified: '2026-12-26',
    dueDate: '2027-01-25',       /* ⇒ 월요일 (국세기본법 제5조 연장 없음) */
    nextDueDate: '2028-01-25',   /* ⇒ 화요일 */
    taxRatePct: 10,              /* 부가가치세율 10% */
    simplifiedLimit: 104000000,  /* 미만 — 간이과세 기준 (직전연도 공급대가) */
    specialLimit: 48000000,      /* 미만 — 부동산임대업·과세유흥장소 간이 기준 */
    exemptionLimit: 48000000,    /* 미만 — 납부의무 면제 (해당 과세기간 환산 공급대가) */
    invoiceLimit: 48000000,      /* 이상 — 세금계산서 발급의무 (직전연도 공급대가) */
    purchaseRatePct: 0.5,        /* 매입세금계산서등 수취세액공제 0.5% */
    cardRatePct: 1.3,            /* 신용카드매출전표등 발행세액공제 1.3% (2026년 귀속) */
    cardCap: 10000000,           /* 연간 한도 1,000만 원 (2026년 귀속) */
    cardRateBasePct: 1.0,        /* 원칙 공제율 (일몰 후 기본값) */
    cardCapBase: 5000000,        /* 원칙 한도 (일몰 후 기본값) */
    maxMonths: 12
  };

  /* 업종별 부가가치율 — 부가가치세법 시행령 제111조② (2021.7.1. 이후 공급분) */
  var INDUSTRIES = [
    {
      id: 'retail',
      valueRatePct: 15,
      shortLabel: '소매업·음식점업 등',
      label: '소매업 · 재생용 재료 수집·판매업 · 음식점업',
      cardDefault: true,
      cardHint: '소매업·음식점업은 신용카드·현금영수증 발행세액공제 대상입니다. 재생용 재료 수집·판매업은 세무서에 확인하세요.'
    },
    {
      id: 'manufacture',
      valueRatePct: 20,
      shortLabel: '제조업·농림어업 등',
      label: '제조업 · 농업·임업 및 어업 · 소화물 전문 운송업',
      cardDefault: false,
      cardHint: '이 업종은 원칙적으로 신용카드·현금영수증 발행세액공제 대상이 아닙니다.'
    },
    {
      id: 'lodging',
      valueRatePct: 25,
      shortLabel: '숙박업',
      label: '숙박업',
      cardDefault: true,
      cardHint: '숙박업은 신용카드·현금영수증 발행세액공제 대상입니다.'
    },
    {
      id: 'construction',
      valueRatePct: 30,
      shortLabel: '건설업·운수창고·정보통신업',
      label: '건설업 · 운수 및 창고업(소화물 전문 운송업 제외) · 정보통신업',
      cardDefault: false,
      cardHint: '여객운송업을 하는 경우에만 발행세액공제 대상입니다(건설업·창고업·정보통신업은 미대상).'
    },
    {
      id: 'finance',
      valueRatePct: 40,
      shortLabel: '금융보험·전문기술·부동산임대업',
      label: '금융 및 보험 관련 서비스업 · 전문·과학 및 기술서비스업(인물사진·행사용 영상 촬영업 제외) · 사업시설관리·사업지원 및 임대서비스업 · 부동산 관련 서비스업 · 부동산임대업',
      cardDefault: false,
      cardHint: '전문직(변호사·회계사·세무사 등)·행정사업 등 일부만 대상입니다. 부동산임대업·금융보험업은 미대상입니다.'
    },
    {
      id: 'other-service',
      valueRatePct: 30,
      shortLabel: '그 밖의 서비스업',
      label: '그 밖의 서비스업',
      cardDefault: false,
      cardHint: '미용·욕탕업, 입장권 발행업, 수의업 등은 대상입니다. 내 업종이 해당하면 체크하세요.'
    }
  ];

  var STORAGE_KEY = 'simplifiedVat.v1.state';
  var OWNER_MARK = 'role="note" data-kji="slot"';

  /* ---------- 숫자·표시 도우미 ---------- */
  function $(sel, root) { return (root || document).querySelector(sel); }
  function $$(sel, root) { return Array.prototype.slice.call((root || document).querySelectorAll(sel)); }
  function esc(s) {
    return String(s).replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;').replace(/"/g, '&quot;');
  }
  function toInt(v) {
    var n = parseInt(String(v === undefined || v === null ? '' : v).replace(/[^0-9-]/g, ''), 10);
    return isFinite(n) ? n : 0;
  }
  function nonNegInt(v) {
    var n = toInt(v);
    return n > 0 ? n : 0;
  }
  function clampInt(v, min, max, fallback) {
    var n = toInt(v);
    if (!isFinite(n)) n = fallback;
    if (n < min) n = min;
    if (n > max) n = max;
    return n;
  }
  function fmtWon(n) { return Math.round(n).toLocaleString('ko-KR') + '원'; }
  function fmtNum(n) { return Math.round(n).toLocaleString('ko-KR'); }
  function fmtPct(n) {
    var d = Math.round(n * 100) / 100;
    return (d === Math.floor(d) ? String(d) : String(d)) + '%';
  }
  function pad2(n) { return (n < 10 ? '0' : '') + n; }

  function getIndustry(id) {
    for (var i = 0; i < INDUSTRIES.length; i++) {
      if (INDUSTRIES[i].id === id) return INDUSTRIES[i];
    }
    return INDUSTRIES[0];
  }

  /* ---------- 핵심 계산 엔진 (순수 함수) ---------- */
  function computeVat(input) {
    input = input || {};
    var ind = getIndustry(input.industryId);
    var vp = ind.valueRatePct;

    var supply = nonNegInt(input.supply);
    var months = clampInt(input.months === undefined || input.months === null ? 12 : input.months, 1, POLICY.maxMonths, 12);
    var purchase = nonNegInt(input.purchase);
    var cardSales = nonNegInt(input.cardSales);
    var cardEligible = input.cardEligible === true;
    var prepaid = nonNegInt(input.prepaid);

    /* 12개월 환산 공급대가 (부가가치세법 제69조③) — 1개월 미만 끝수는 1개월로 본 개월 수 */
    var annualizedSupply = months === 12 ? supply : Math.round(supply * 12 / months);

    /* 납부의무 면제: 환산 공급대가 4,800만 원 "미만" (딱 4,800만 원은 과세) */
    var exempt = annualizedSupply < POLICY.exemptionLimit;

    /* 간이과세 적용 기준(직전연도 공급대가 1억 400만 원 미만) — 초과 시 다음 해 7.1 일반 전환 안내 */
    var convertedToGeneral = annualizedSupply >= POLICY.simplifiedLimit;

    /* ① 매출세액 = 공급대가 × 업종별 부가가치율 × 10% (원 단위 미만 버림) */
    var salesTax = Math.floor(supply * vp / 1000);

    /* ② 매입세금계산서등 수취세액공제 = 매입 공급대가 × 0.5% */
    var purchaseCreditRaw = Math.floor(purchase * 5 / 1000);
    var purchaseCredit = Math.min(purchaseCreditRaw, salesTax);

    /* ③ 신용카드매출전표등 발행세액공제 = 발급·결제금액 × 1.3%, 연간 1,000만 원 한도 (대상 업종만) */
    var cardCreditUncapped = cardEligible ? Math.floor(cardSales * 13 / 1000) : 0;
    var cardCreditRaw = cardEligible ? Math.min(cardCreditUncapped, POLICY.cardCap) : 0;
    var cardCapApplied = cardEligible && cardCreditUncapped > POLICY.cardCap;

    /* ④ 공제 합계 — 납부세액 한도 (초과분은 사라짐: 제63조⑥) */
    var creditRaw = purchaseCreditRaw + cardCreditRaw;
    var creditApplied = Math.min(creditRaw, salesTax);
    var creditDropped = creditRaw - creditApplied;

    /* ⑤ 연 납부세액 */
    var annualTax = salesTax - creditApplied;

    /* 면제면 납부세액 0원 (재고납부세액·가산세는 면제 대상 아님 — 이 계산기 미반영) */
    var assessedTax = exempt ? 0 : annualTax;

    /* ⑥·⑦ 7월 예정부과(예정신고) 기납부세액 차감 */
    var prepaidApplied = exempt ? 0 : Math.min(prepaid, annualTax);
    var payable = exempt ? 0 : Math.max(0, annualTax - prepaid);
    /* 신고서 ㉮−㉯−㉰−㉱ 가 음수면 '환급받을 세액' (별지 제44호서식 (29)란) */
    var refund = Math.max(0, prepaid - assessedTax);

    var hasAny = supply > 0 || purchase > 0 || cardSales > 0 || prepaid > 0;

    return {
      industryId: ind.id,
      industryLabel: ind.label,
      valueRatePct: vp,
      supply: supply,
      months: months,
      annualizedSupply: annualizedSupply,
      purchase: purchase,
      cardSales: cardSales,
      cardEligible: cardEligible,
      prepaid: prepaid,
      exempt: exempt,
      convertedToGeneral: convertedToGeneral,
      salesTax: salesTax,
      purchaseCreditRaw: purchaseCreditRaw,
      purchaseCredit: purchaseCredit,
      cardCreditUncapped: cardCreditUncapped,
      cardCreditRaw: cardCreditRaw,
      cardCredit: Math.min(cardCreditRaw, Math.max(0, salesTax - purchaseCredit)),
      cardCapApplied: cardCapApplied,
      creditRaw: creditRaw,
      creditApplied: creditApplied,
      creditDropped: creditDropped,
      annualTax: annualTax,
      assessedTax: assessedTax,
      prepaidApplied: prepaidApplied,
      payable: payable,
      refund: refund,
      hasAny: hasAny
    };
  }

  /* ---------- 신고 D-day ---------- */
  function parseISO(s) {
    var m = /^(\d{4})-(\d{2})-(\d{2})$/.exec(String(s || ''));
    if (!m) return null;
    return Date.UTC(Number(m[1]), Number(m[2]) - 1, Number(m[3]));
  }
  var DAY_MS = 86400000;
  function kstTodayISO(now) {
    /* 기기 시간대와 무관하게 한국 시간(UTC+9) 기준 날짜 */
    var t = now ? now.getTime() : Date.now();
    var k = new Date(t + 9 * 3600000);
    return k.getUTCFullYear() + '-' + pad2(k.getUTCMonth() + 1) + '-' + pad2(k.getUTCDate());
  }
  function computeDday(todayISO) {
    var today = parseISO(todayISO);
    var due = parseISO(POLICY.dueDate);
    var next = parseISO(POLICY.nextDueDate);
    if (today === null) return { status: 'unknown', days: null, label: '' };
    var diff = Math.round((due - today) / DAY_MS);
    if (diff > 0) {
      return {
        status: 'before', days: diff, dueDate: POLICY.dueDate,
        label: 'D-' + diff,
        text: '2027년 1월 25일(월) 확정신고까지 ' + diff + '일 남았어요'
      };
    }
    if (diff === 0) {
      return {
        status: 'today', days: 0, dueDate: POLICY.dueDate,
        label: 'D-DAY',
        text: '오늘이 2027년 1월 25일(월) 확정신고 마감일이에요'
      };
    }
    var nextDiff = Math.round((next - today) / DAY_MS);
    if (nextDiff > 0) {
      return {
        status: 'after', days: diff, nextDays: nextDiff, dueDate: POLICY.dueDate,
        label: 'D-' + nextDiff,
        text: '2026년 귀속 확정신고 기한이 지났어요 · 다음 기한 2028년 1월 25일(화)까지 ' + nextDiff + '일'
      };
    }
    if (nextDiff === 0) {
      return {
        status: 'after', days: diff, nextDays: 0, dueDate: POLICY.dueDate,
        label: 'D-DAY',
        text: '오늘이 다음 기한 2028년 1월 25일(화) 확정신고 마감일이에요'
      };
    }
    return {
      status: 'ended', days: diff, nextDays: nextDiff, dueDate: POLICY.dueDate,
      label: '기한 종료',
      text: '2026년 귀속 확정신고 기한이 지났어요 · 기한 후 신고는 홈택스에서 하세요'
    };
  }

  /* ---------- 요약 텍스트 ---------- */
  function buildSummary(r) {
    var lines = [];
    lines.push('[간이과세 부가세 계산기 · 2026년 귀속 / 2027-01-25(월) 확정신고]');
    lines.push('업종: ' + r.industryLabel + ' (부가가치율 ' + r.valueRatePct + '%)');
    lines.push('연간 공급대가(부가세 포함): ' + fmtWon(r.supply) + ' · 과세기간 ' + r.months + '개월');
    lines.push('환산 공급대가: ' + fmtWon(r.annualizedSupply) + (r.months < 12 ? ' (공급대가 ÷ ' + r.months + '개월 × 12)' : ''));
    lines.push('매입세금계산서·카드·현금영수증 수취액(공급대가): ' + fmtWon(r.purchase));
    lines.push('신용카드·현금영수증 매출액: ' + fmtWon(r.cardSales) + (r.cardEligible ? ' (발행세액공제 대상)' : ' (발행세액공제 미대상 — 공제 0원)'));
    lines.push('7월 예정부과(예정신고) 납부액: ' + fmtWon(r.prepaid));
    lines.push('');
    lines.push('① 매출세액: ' + fmtWon(r.salesTax));
    lines.push('② 매입 공제(0.5%): ' + fmtWon(r.purchaseCreditRaw));
    lines.push('③ 카드·현금영수증 발행 공제(1.3%): ' + fmtWon(r.cardCreditRaw) + (r.cardCapApplied ? ' (연 1,000만 원 한도 적용)' : ''));
    lines.push('④ 공제 합계(납부세액 한도 적용): ' + fmtWon(r.creditApplied) + (r.creditDropped > 0 ? ' · 한도 초과로 사라진 공제 ' + fmtWon(r.creditDropped) : ''));
    lines.push('⑤ 연 납부세액: ' + fmtWon(r.annualTax));
    lines.push('⑥ 7월 예정부과 차감: ' + fmtWon(r.prepaidApplied));
    lines.push('⑦ 2027-01-25 납부할 세액: ' + fmtWon(r.payable));
    if (r.exempt) {
      lines.push('판정: 납부면제 — 환산 공급대가 4,800만 원 미만 (신고 의무는 남습니다)');
    } else {
      lines.push('판정: 과세 — 환산 공급대가 4,800만 원 이상');
    }
    if (r.refund > 0) {
      lines.push('환급 대상 세액(신고서 29란 "환급받을 세액"): ' + fmtWon(r.refund) + ' — 홈택스·관할 세무서에서 확인');
    }
    if (r.convertedToGeneral) {
      lines.push('참고: 연환산 공급대가 1억 400만 원 이상 → 2027년 7월 1일부터 일반과세자 전환 예정');
    }
    lines.push('');
    lines.push(CFG.disclaimer || '본 계산 결과는 참고용 간이 추정이며 세무 자문이 아닙니다. 실제 신고 세액은 국세청 홈택스 및 세무 전문가와 확인하세요.');
    return lines.join('\n');
  }

  /* ---------- localStorage (체크리스트) ---------- */
  function loadState() {
    try {
      var raw = window.localStorage.getItem(STORAGE_KEY);
      if (!raw) return { v: 1, checks: {} };
      var obj = JSON.parse(raw);
      if (!obj || typeof obj !== 'object' || typeof obj.checks !== 'object' || obj.checks === null) {
        return { v: 1, checks: {} };
      }
      return { v: 1, checks: obj.checks };
    } catch (e) {
      return { v: 1, checks: {} };
    }
  }
  function saveState(state) {
    try {
      state.v = 1;
      state.updatedAt = new Date().toISOString();
      window.localStorage.setItem(STORAGE_KEY, JSON.stringify(state));
      return true;
    } catch (e) {
      return false;
    }
  }

  /* ---------- 슬롯 렌더 (모두 enabled:false면 아무것도 그리지 않음) ---------- */
  function renderSlots() {
    var slots = [
      { key: 'paidGuide', sel: '#slot-paid-guide' },
      { key: 'coupangMidBanner', sel: '#slot-coupang-mid', event: 'coupang:simplified-vat-calc-mid' },
      { key: 'coupangBanner', sel: '#slot-coupang-banner', event: 'coupang:simplified-vat-calc-bottom' }
    ];
    slots.forEach(function (s) {
      var host = $(s.sel);
      if (!host) return;
      var c = CFG[s.key];
      host.innerHTML = '';
      if (!c || c.enabled !== true || !c.url) { host.hidden = true; return; }
      host.hidden = false;
      var isCoupang = s.key !== 'paidGuide';
      var badge = c.badge || (isCoupang ? '쿠팡 파트너스' : '');
      var html = '';
      html += '<a class="slot-card" href="' + esc(c.url) + '" target="_blank" rel="noopener ' + (isCoupang ? 'sponsored' : 'nofollow') + '" ' + OWNER_MARK + (s.event ? ' data-goatcounter-click="' + esc(s.event) + '"' : '') + '>';
      if (badge) html += '<span class="slot-badge">' + esc(badge) + '</span>';
      if (c.kicker) html += '<span class="slot-kicker">' + esc(c.kicker) + '</span>';
      if (c.title) html += '<strong class="slot-title">' + esc(c.title) + '</strong>';
      if (c.description) html += '<span class="slot-desc">' + esc(c.description) + '</span>';
      if (c.priceLabel) html += '<span class="slot-price">' + esc(c.priceLabel) + '</span>';
      if (c.ctaLabel) html += '<span class="slot-cta">' + esc(c.ctaLabel) + ' →</span>';
      html += '</a>';
      if (isCoupang && c.disclosure) html += '<p class="slot-disclosure">' + esc(c.disclosure) + '</p>';
      if (c.note) html += '<p class="slot-note">' + esc(c.note) + '</p>';
      host.innerHTML = html;
    });
    // 동적 슬롯 재렌더 후 GoatCounter 클릭 이벤트 재바인딩
    if (window.goatcounter && typeof window.goatcounter.bind_events === 'function') window.goatcounter.bind_events();
  }

  /* ---------- Analytics (goatcounter) — enabled:true일 때만 ---------- */
  function initAnalytics() {
    var a = CFG.analytics && CFG.analytics.goatcounter;
    if (!a || a.enabled !== true || !a.siteCode) return;
    var s = document.createElement('script');
    s.async = true;
    s.setAttribute('data-goatcounter', 'https://' + a.siteCode + '.goatcounter.com/count');
    s.src = 'https://gc.zgo.at/count.js';
    document.head.appendChild(s);
  }

  /* ---------- DOM ---------- */
  var els = {};
  var state = { v: 1, checks: {} };
  var toastTimer = null;

  function readInputs() {
    return {
      industryId: els.industry ? els.industry.value : 'retail',
      supply: els.supply ? els.supply.value : '',
      months: els.months ? els.months.value : '12',
      purchase: els.purchase ? els.purchase.value : '',
      cardSales: els.cardSales ? els.cardSales.value : '',
      cardEligible: els.cardEligible ? els.cardEligible.checked : false,
      prepaid: els.prepaid ? els.prepaid.value : ''
    };
  }

  function showToast(msg) {
    if (!els.toast) return;
    els.toast.textContent = msg;
    els.toast.classList.add('is-on');
    if (toastTimer) window.clearTimeout(toastTimer);
    toastTimer = window.setTimeout(function () { els.toast.classList.remove('is-on'); }, 2200);
  }

  function renderResult() {
    var raw = readInputs();
    var r = computeVat(raw);
    var lastResult = r;
    window.__svtLast = r;

    /* 업종 힌트 */
    var ind = getIndustry(raw.industryId);
    if (els.cardHint) els.cardHint.textContent = ind.cardHint;
    if (els.industryDetail) els.industryDetail.textContent = ind.label;

    /* D-day 배지 */
    if (els.ddayText) {
      var d = computeDday(kstTodayISO());
      els.ddayText.textContent = d.text;
      if (els.ddayLabel) els.ddayLabel.textContent = d.label;
      if (els.ddayBadge) els.ddayBadge.setAttribute('data-status', d.status);
    }

    if (!r.hasAny) {
      if (els.resultEmpty) els.resultEmpty.hidden = false;
      if (els.resultBody) els.resultBody.hidden = true;
      if (els.resultStatus) els.resultStatus.textContent = '계산 대기';
      if (els.resultStatus) els.resultStatus.setAttribute('data-tone', 'idle');
      if (els.resultPayable) els.resultPayable.textContent = '—';
      if (els.resultCaption) els.resultCaption.textContent = '연간 공급대가(부가세 포함)를 입력하면 예상 세액이 계산됩니다.';
      return;
    }

    if (els.resultEmpty) els.resultEmpty.hidden = true;
    if (els.resultBody) els.resultBody.hidden = false;

    /* 상태 배지 + 큰 금액 */
    var tone, statusText, bigText, caption;
    if (r.exempt) {
      tone = 'exempt';
      statusText = '납부면제';
      bigText = '0원';
      caption = '환산 공급대가 ' + fmtWon(r.annualizedSupply) + ' < 4,800만 원 → 납부의무 면제. 그래도 2027년 1월 25일(월)까지 신고서는 제출해야 해요.';
    } else if (r.payable > 0) {
      tone = 'pay';
      statusText = '과세 · 납부 예상';
      bigText = fmtWon(r.payable);
      caption = '2027년 1월 25일(월)까지 납부할 예상 세액입니다.';
    } else if (r.refund > 0) {
      tone = 'refund';
      statusText = '환급 대상';
      bigText = fmtWon(r.refund);
      caption = '7월 예정부과 기납부세액이 연 납부세액보다 커서 차액은 신고서 29란의 "환급받을 세액"에 해당합니다. 환급 여부·금액은 홈택스·관할 세무서에서 확인하세요.';
    } else {
      tone = 'zero';
      statusText = '낼 세액 0원';
      bigText = '0원';
      caption = '공제로 납부세액이 0원이 되었습니다. 초과 공제분은 환급되지 않습니다.';
    }
    if (els.resultStatus) { els.resultStatus.textContent = statusText; els.resultStatus.setAttribute('data-tone', tone); }
    if (els.resultPayable) els.resultPayable.textContent = bigText;
    if (els.resultCaption) els.resultCaption.textContent = caption;
    if (els.resultBigLabel) {
      els.resultBigLabel.textContent = r.exempt ? '납부할 세액 (면제)' : (tone === 'refund' ? '환급 대상 세액' : '2027-01-25 납부할 세액');
    }

    /* 계산 근거 */
    if (els.outValueRate) els.outValueRate.textContent = r.valueRatePct + '%';
    if (els.outSupply) els.outSupply.textContent = fmtWon(r.supply);
    if (els.outAnnualized) {
      els.outAnnualized.textContent = fmtWon(r.annualizedSupply) +
        (r.months < 12 ? ' (' + fmtWon(r.supply) + ' ÷ ' + r.months + '개월 × 12)' : '');
    }
    if (els.outSalesTax) els.outSalesTax.textContent = fmtWon(r.salesTax);
    if (els.outSalesTaxFormula) els.outSalesTaxFormula.textContent = fmtWon(r.supply) + ' × ' + r.valueRatePct + '% × 10%';
    if (els.outPurchaseCredit) els.outPurchaseCredit.textContent = fmtWon(r.purchaseCreditRaw);
    if (els.outPurchaseFormula) els.outPurchaseFormula.textContent = fmtWon(r.purchase) + ' × 0.5%';
    if (els.outCardCredit) els.outCardCredit.textContent = fmtWon(r.cardCreditRaw);
    if (els.outCardFormula) {
      els.outCardFormula.textContent = r.cardEligible
        ? fmtWon(r.cardSales) + ' × 1.3%' + (r.cardCapApplied ? ' → 연 1,000만 원 한도 적용' : '')
        : '발행세액공제 대상 업종이 아님 → 0원';
    }
    if (els.outCreditTotal) els.outCreditTotal.textContent = fmtWon(r.creditApplied);
    if (els.outCreditDroppedRow) {
      els.outCreditDroppedRow.hidden = !(r.creditDropped > 0);
      if (els.outCreditDropped) els.outCreditDropped.textContent = fmtWon(r.creditDropped);
    }
    if (els.outAnnualTax) els.outAnnualTax.textContent = fmtWon(r.annualTax);
    if (els.outPrepaid) els.outPrepaid.textContent = r.exempt ? fmtWon(0) + ' (면제로 반영 안 함)' : '− ' + fmtWon(r.prepaidApplied);
    if (els.outPayable) els.outPayable.textContent = fmtWon(r.payable);
    if (els.outRefundRow) {
      els.outRefundRow.hidden = !(r.refund > 0);
      if (els.outRefund) els.outRefund.textContent = fmtWon(r.refund);
    }
    if (els.exemptNote) els.exemptNote.hidden = !r.exempt;
    if (els.convertNote) els.convertNote.hidden = !r.convertedToGeneral;
    if (els.exemptHint) els.exemptHint.hidden = r.exempt;
    if (els.resultFootnote) {
      els.resultFootnote.textContent = CFG.disclaimer || '';
    }
    return lastResult;
  }

  function updateCardEligibleByIndustry(force) {
    if (!els.cardEligible || !els.industry) return;
    if (!force && els.cardEligible.getAttribute('data-touched') === '1') return;
    var ind = getIndustry(els.industry.value);
    els.cardEligible.checked = ind.cardDefault === true;
  }

  function formatFieldOnBlur(el) {
    if (!el) return;
    var n = nonNegInt(el.value);
    el.value = n > 0 ? fmtNum(n) : '';
  }

  function resetInputs() {
    if (els.industry) els.industry.value = INDUSTRIES[0].id;
    if (els.months) els.months.value = '12';
    ['supply', 'purchase', 'cardSales', 'prepaid'].forEach(function (k) {
      if (els[k]) els[k].value = '';
    });
    if (els.cardEligible) { els.cardEligible.checked = true; els.cardEligible.removeAttribute('data-touched'); }
    updateCardEligibleByIndustry(true);
    renderResult();
    showToast('입력값을 초기화했어요');
  }

  function copySummary() {
    var raw = readInputs();
    var r = computeVat(raw);
    if (!r.hasAny) { showToast('먼저 금액을 입력해 주세요'); return; }
    var text = buildSummary(r);
    function fallback() {
      var ta = document.createElement('textarea');
      ta.value = text;
      ta.setAttribute('readonly', '');
      ta.style.position = 'fixed';
      ta.style.top = '-1000px';
      document.body.appendChild(ta);
      ta.select();
      var ok = false;
      try { ok = document.execCommand('copy'); } catch (e) { ok = false; }
      document.body.removeChild(ta);
      showToast(ok ? '결과 요약을 복사했어요' : '복사가 막혀 있어요 — 직접 선택해 복사해 주세요');
    }
    if (navigator.clipboard && navigator.clipboard.writeText) {
      navigator.clipboard.writeText(text).then(function () { showToast('결과 요약을 복사했어요'); }, fallback);
    } else {
      fallback();
    }
  }

  /* ---------- 체크리스트 ---------- */
  function applyChecklistState() {
    $$('#checklist input[type="checkbox"]').forEach(function (cb) {
      var id = cb.getAttribute('data-check-id');
      cb.checked = state.checks[id] === true;
      var item = cb.closest('.check-item');
      if (item) item.classList.toggle('is-done', cb.checked);
    });
  }
  function updateChecklistProgress() {
    var boxes = $$('#checklist input[type="checkbox"]');
    var done = boxes.filter(function (b) { return b.checked; }).length;
    if (els.checkProgress) els.checkProgress.textContent = done + ' / ' + boxes.length + ' 완료';
    if (els.checkBarFill) els.checkBarFill.style.width = boxes.length ? Math.round(done / boxes.length * 100) + '%' : '0%';
  }
  function bindChecklist() {
    var boxes = $$('#checklist input[type="checkbox"]');
    boxes.forEach(function (cb) {
      cb.addEventListener('change', function () {
        var id = cb.getAttribute('data-check-id');
        if (cb.checked) state.checks[id] = true; else delete state.checks[id];
        var item = cb.closest('.check-item');
        if (item) item.classList.toggle('is-done', cb.checked);
        saveState(state);
        updateChecklistProgress();
      });
    });
    updateChecklistProgress();
  }

  function bindEvents() {
    [els.supply, els.purchase, els.cardSales, els.prepaid].forEach(function (el) {
      if (!el) return;
      el.addEventListener('input', function () {
        el.value = el.value.replace(/[^0-9]/g, '');
        renderResult();
      });
      el.addEventListener('blur', function () { formatFieldOnBlur(el); renderResult(); });
      el.addEventListener('focus', function () { el.select && el.select(); });
    });
    if (els.industry) {
      els.industry.addEventListener('change', function () {
        updateCardEligibleByIndustry(false);
        renderResult();
      });
    }
    if (els.months) els.months.addEventListener('change', renderResult);
    if (els.cardEligible) {
      els.cardEligible.addEventListener('change', function () {
        els.cardEligible.setAttribute('data-touched', '1');
        renderResult();
      });
    }
    if (els.btnCopy) els.btnCopy.addEventListener('click', copySummary);
    if (els.btnReset) els.btnReset.addEventListener('click', resetInputs);
    if (els.btnCheckReset) {
      els.btnCheckReset.addEventListener('click', function () {
        state = { v: 1, checks: {} };
        saveState(state);
        applyChecklistState();
        updateChecklistProgress();
        showToast('체크리스트를 모두 해제했어요');
      });
    }
  }

  function init() {
    els = {
      ddayBadge: $('#dday-badge'), ddayLabel: $('#dday-label'), ddayText: $('#dday-text'),
      industry: $('#input-industry'), supply: $('#input-supply'), months: $('#input-months'),
      purchase: $('#input-purchase'), cardSales: $('#input-card-sales'), cardEligible: $('#input-card-eligible'),
      prepaid: $('#input-prepaid'), cardHint: $('#card-eligible-hint'), industryDetail: $('#industry-detail'),
      btnCopy: $('#btn-copy'), btnReset: $('#btn-reset'), btnCheckReset: $('#btn-check-reset'),
      resultEmpty: $('#result-empty'), resultBody: $('#result-body'),
      resultStatus: $('#result-status'), resultBigLabel: $('#result-big-label'),
      resultPayable: $('#result-payable'), resultCaption: $('#result-caption'),
      outValueRate: $('#out-value-rate'), outSupply: $('#out-supply'), outAnnualized: $('#out-annualized'),
      outSalesTax: $('#out-sales-tax'), outSalesTaxFormula: $('#out-sales-tax-formula'),
      outPurchaseCredit: $('#out-purchase-credit'), outPurchaseFormula: $('#out-purchase-formula'),
      outCardCredit: $('#out-card-credit'), outCardFormula: $('#out-card-formula'),
      outCreditTotal: $('#out-credit-total'), outCreditDroppedRow: $('#out-credit-dropped-row'), outCreditDropped: $('#out-credit-dropped'),
      outAnnualTax: $('#out-annual-tax'), outPrepaid: $('#out-prepaid'),
      outPayable: $('#out-payable'), outRefundRow: $('#out-refund-row'), outRefund: $('#out-refund'),
      exemptNote: $('#exempt-note'), convertNote: $('#convert-note'), exemptHint: $('#exempt-hint'),
      resultFootnote: $('#result-footnote'),
      checkProgress: $('#check-progress'), checkBarFill: $('#check-bar-fill'),
      toast: $('#toast')
    };

    state = loadState();
    applyChecklistState();
    bindChecklist();
    updateCardEligibleByIndustry(true);
    bindEvents();
    renderSlots();
    initAnalytics();
    renderResult();
  }

  window.SimplifiedVatApp = {
    POLICY: POLICY,
    INDUSTRIES: INDUSTRIES,
    STORAGE_KEY: STORAGE_KEY,
    computeVat: computeVat,
    computeDday: computeDday,
    kstTodayISO: kstTodayISO,
    buildSummary: buildSummary,
    fmtWon: fmtWon
  };

  if (document.readyState === 'loading') {
    document.addEventListener('DOMContentLoaded', init);
  } else {
    init();
  }
})();
