// Apply the saved theme before first paint, so a dark-mode user does not get a
// flash of the light theme. Its own file rather than inline: the site's
// Content-Security-Policy (deploy/mgs-security-headers.conf) allows no inline
// script, and the inline copy was silently blocked on every page load.
// "Match system" is resolved to light or dark too, so the [data-theme="dark"]
// component styles apply, and re-resolved when the phone switches theme.
(function () {
  function apply() {
    try {
      var t = localStorage.getItem('theme') || 'system';
      if (t !== 'dark' && t !== 'light') t = window.matchMedia && window.matchMedia('(prefers-color-scheme: dark)').matches ? 'dark' : 'light';
      document.documentElement.setAttribute('data-theme', t);
    } catch (e) {}
  }
  apply();
  try {
    var mq = window.matchMedia('(prefers-color-scheme: dark)');
    if (mq.addEventListener) mq.addEventListener('change', apply); else mq.addListener(apply); // Safari before 14
  } catch (e) {}
})();
