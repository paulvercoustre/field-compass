// Adds a hairline border under the nav once the page scrolls.
// Kept in its own file so the site's CSP can stay `script-src 'self'`.
(function () {
  var nav = document.getElementById('nav');
  if (!nav) return;
  var apply = function () {
    nav.dataset.scrolled = window.scrollY > 8 ? 'true' : 'false';
  };
  apply();
  window.addEventListener('scroll', apply, { passive: true });
})();

// The phone menu closes once a link is followed (some stay on this page), on
// Escape, and on a tap elsewhere. It opens without JavaScript.
(function () {
  var menu = document.querySelector('.menu');
  if (!menu) return;
  document.addEventListener('click', function (event) {
    if (event.target.closest('.menu__panel a') || !menu.contains(event.target)) menu.open = false;
  });
  document.addEventListener('keydown', function (event) {
    if (event.key !== 'Escape' || !menu.open) return;
    menu.open = false;
    menu.querySelector('summary').focus();
  });
})();

// Plays each animated picture once, when it scrolls into view. Without this,
// or with reduced motion, it shows its last frame (see styles.css).
(function () {
  if (!window.IntersectionObserver || window.matchMedia('(prefers-reduced-motion: reduce)').matches) return;
  var observer = new IntersectionObserver(
    function (entries) {
      entries.forEach(function (entry) {
        if (!entry.isIntersecting) return;
        entry.target.classList.add('is-playing');
        observer.unobserve(entry.target);
      });
    },
    // Once it reaches the middle of the screen: a share of its height would
    // never be reached by one taller than the screen.
    { rootMargin: '0px 0px -40% 0px' }
  );
  Array.prototype.forEach.call(document.querySelectorAll('[data-play]'), function (picture) {
    picture.classList.add('is-ready');
    observer.observe(picture);
  });
})();

// Carries campaign tags (?utm_source=linkedin...) from this page onto its links
// to the app, so the app can record which campaign a signup came from, and onto
// the links between pages, so they survive a stop at the form test page.
// Without tags, passes on the site that sent the visitor here (ref=...), which
// the app would otherwise only see as fieldcompass.org. utm_content says which
// page led to the app, unless the campaign already uses it.
(function () {
  var KEYS = ['utm_source', 'utm_medium', 'utm_campaign', 'utm_content', 'ref'];
  var params = new URLSearchParams(window.location.search);
  var forward = new URLSearchParams();
  KEYS.forEach(function (key) {
    var value = params.get(key);
    if (value) forward.set(key, value);
  });
  if (!forward.toString() && document.referrer) {
    try {
      var host = new URL(document.referrer).hostname;
      if (host && host !== window.location.hostname) forward.set('ref', host);
    } catch (e) {
      // A malformed referrer: nothing to pass on.
    }
  }
  var add = function (selector, tags) {
    Array.prototype.forEach.call(document.querySelectorAll(selector), function (link) {
      var url = new URL(link.href);
      tags.forEach(function (value, key) {
        url.searchParams.set(key, value);
      });
      link.href = url.toString();
    });
  };
  if (forward.toString()) add('a[href^="/"]', forward);
  if (!forward.has('utm_content')) {
    forward.set('utm_content', window.location.pathname.replace(/^\/|\/$/g, '') || 'home');
  }
  add('a[href^="https://app."]', forward);
})();
