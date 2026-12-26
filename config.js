/* ==========================================================================
   간이과세 부가세 계산기 · 간이부가세 노트 (가제 슬러그 simplified-vat-calc)
   --------------------------------------------------------------------------
   이 파일만 수정하면 사이트에 바로 반영됩니다. (빌드 과정 없음)

   1) siteUrl — 배포 주소 (canonical · og:url 등)
   2) analytics.goatcounter — 방문자 통계 슬롯 (GoatCounter, 쿠키리스·비공개)
      · 2026-12-26 대표님 승인("게시")으로 enabled:true · siteCode:'koreansumilim'
   3) coupangMidBanner — 입력 카드 아래 '에디터 추천 팁' 카드 슬롯 (enabled:false)
   4) coupangBanner — 페이지 하단 배너 슬롯 (enabled:false)
   5) paidGuide — 유료 가이드/전자책 슬롯 (enabled:false · url:"" — 미확정 상품
      가격·링크는 하드코딩하지 않음)
   6) 세법 기준은 app.js 상단 POLICY 객체에 정리
      (부가가치세법 제46조·제61조·제63조·제66조·제67조·제69조, 시행령 제109조·제111조
       · 2026-12-26 확인)
   ========================================================================== */

window.SIMPLIFIED_VAT_CONFIG = {
  siteName: '간이과세 부가세 계산기 — 2026년 귀속 · 2027년 1월 25일 확정신고 | 간이부가세 노트',
  publisherName: '간이부가세 노트',
  updated: '2026-12-26',

  /* 배포 주소 (원격 푸시·배포는 별도 승인 후) */
  siteUrl: 'https://koreansumilim.github.io/simplified-vat-calc/',

  /* 방문자 통계 — 2026-12-26 대표님 승인("게시")으로 활성화 (GoatCounter, 쿠키리스·비공개) */
  analytics: {
    goatcounter: { enabled: true, siteCode: 'koreansumilim' }
  },

  /* 쿠팡 파트너스 중간 추천 카드 슬롯 — 링크 발급·대표님 승인 전이므로 비활성 */
  coupangMidBanner: {
    enabled: false,
    kicker: '',
    title: '',
    description: '',
    ctaLabel: '',
    url: '',
    disclosure: '이 포스팅은 쿠팡 파트너스 활동의 일환으로, 이에 따른 일정액의 수수료를 제공받습니다.'
  },

  /* 쿠팡 파트너스 하단 배너 슬롯 — 비활성 */
  coupangBanner: {
    enabled: false,
    badge: '쿠팡 파트너스',
    title: '',
    description: '',
    imageUrl: '',
    ctaLabel: '',
    url: '',
    disclosure: '이 포스팅은 쿠팡 파트너스 활동의 일환으로, 이에 따른 일정액의 수수료를 제공받습니다.'
  },

  /* 유료 가이드 슬롯 — 상품·가격·링크 확정 전이므로 비활성 */
  paidGuide: {
    enabled: false,
    badge: '',
    title: '',
    description: '',
    priceLabel: '',
    priceNote: '',
    ctaLabel: '',
    url: '',
    note: ''
  },

  /* 필수 고지문 */
  disclaimer: '본 계산 결과는 참고용 간이 추정이며 세무 자문이 아닙니다. 실제 신고 세액은 국세청 홈택스 및 세무 전문가와 확인하세요.'
};
