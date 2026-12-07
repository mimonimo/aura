/* 경과 시간 글: 화면 어디서나 같은 꼴: 60초 미만 「45초」, 1시간 미만 「3분 12초」, 그 뒤 「1시간 5분」.
 * 서버 쪽은 zzaimy.app.metrics.elapsed_text(Jinja 필터 elapsed)가 같은 규칙이다. digits 를 주면 60초 미만에 소수 자리(작업 내역 걸음 시간). */
(function () {
  function elapsed(sec, digits) {
    var s = Number(sec);
    if (!isFinite(s) || s < 0) s = 0;
    if (s < 60) {
      var d = digits > 0 ? digits : 0;
      var t = d ? s.toFixed(d) : String(Math.floor(s));
      if (Number(t) >= 60) t = '59';
      return t + '초';
    }
    s = Math.floor(s);
    var h = Math.floor(s / 3600), m = Math.floor((s % 3600) / 60), r = s % 60;
    if (h) return m ? h + '시간 ' + m + '분' : h + '시간';
    return r ? m + '분 ' + r + '초' : m + '분';
  }
  window.AuraTime = {elapsed: elapsed};
})();
