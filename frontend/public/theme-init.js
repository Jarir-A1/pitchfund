// Sets data-theme before the first paint, so a dark-theme visitor never sees a white flash.
// A separate file (not an inline script), so the Content-Security-Policy can forbid inline scripts.
(function () {
  try {
    var c = localStorage.getItem('pitchfund.theme') || 'system';
    var d = c === 'dark' || (c === 'system' && window.matchMedia('(prefers-color-scheme: dark)').matches);
    document.documentElement.setAttribute('data-theme', d ? 'dark' : 'light');
  } catch (e) {
    document.documentElement.setAttribute('data-theme', 'light');
  }
})();
