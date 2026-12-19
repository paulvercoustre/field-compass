// The assistant page (assistant/): its connection steps as tabs, and copy
// buttons. In its own file so the site's CSP can stay `script-src 'self'`.

// Each <section class="provider" data-name="…"> inside [data-providers]
// becomes a tab, so an assistant is added by adding its section. Without
// JavaScript the sections show one after another, each under its heading.
(function () {
  var root = document.querySelector('[data-providers]');
  if (!root) return;
  var sections = Array.prototype.slice.call(root.querySelectorAll('.provider'));
  if (sections.length < 2) return;

  var list = document.createElement('div');
  list.className = 'providers__tabs';
  list.setAttribute('role', 'tablist');
  list.setAttribute('aria-label', 'Your assistant');

  var tabs = sections.map(function (section) {
    var tab = document.createElement('button');
    tab.type = 'button';
    tab.className = 'providers__tab';
    tab.id = 'tab-' + section.id;
    tab.textContent = section.getAttribute('data-name');
    tab.setAttribute('role', 'tab');
    tab.setAttribute('aria-controls', section.id);
    section.setAttribute('role', 'tabpanel');
    section.setAttribute('aria-labelledby', tab.id);
    section.tabIndex = 0;
    list.appendChild(tab);
    return tab;
  });
  root.insertBefore(list, root.firstChild);
  root.classList.add('providers--tabbed');

  var show = function (index) {
    sections.forEach(function (section, i) {
      var on = i === index;
      section.hidden = !on;
      tabs[i].setAttribute('aria-selected', on ? 'true' : 'false');
      tabs[i].tabIndex = on ? 0 : -1;
    });
  };
  // A link to /assistant/#chatgpt opens that tab.
  var fromHash = function () {
    var id = window.location.hash.slice(1);
    for (var i = 0; i < sections.length; i++) {
      if (sections[i].id === id) return i;
    }
    return -1;
  };

  tabs.forEach(function (tab, i) {
    tab.addEventListener('click', function () {
      show(i);
      history.replaceState(null, '', '#' + sections[i].id);
    });
    tab.addEventListener('keydown', function (event) {
      var next = {
        ArrowRight: (i + 1) % tabs.length,
        ArrowLeft: (i - 1 + tabs.length) % tabs.length,
        Home: 0,
        End: tabs.length - 1,
      }[event.key];
      if (next === undefined) return;
      event.preventDefault();
      show(next);
      tabs[next].focus();
    });
  });

  var start = fromHash();
  show(start >= 0 ? start : 0);
  if (start >= 0) root.scrollIntoView();
  window.addEventListener('hashchange', function () {
    var index = fromHash();
    if (index >= 0) show(index);
  });
})();

// Copy buttons, for the connector address and the questions to ask. Hidden
// in the page, as they need JavaScript and a clipboard.
(function () {
  if (!navigator.clipboard) return;
  var buttons = document.querySelectorAll('[data-copy]');
  Array.prototype.forEach.call(buttons, function (button) {
    var label = button.textContent;
    button.hidden = false;
    button.setAttribute('aria-label', 'Copy: ' + button.getAttribute('data-copy'));
    button.addEventListener('click', function () {
      navigator.clipboard.writeText(button.getAttribute('data-copy')).then(function () {
        button.textContent = 'Copied';
        setTimeout(function () {
          button.textContent = label;
        }, 1600);
      });
    });
  });
})();
