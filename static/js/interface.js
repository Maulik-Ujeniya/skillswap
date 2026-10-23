"use strict";
// Presentation preference only. No credentials, account data or server requests.
(() => {
  const root = document.documentElement;
  const system = window.matchMedia('(prefers-color-scheme: dark)');
  let preference = null;
  try {
    const saved = localStorage.getItem('skillswap.interface.theme');
    if (saved === 'light' || saved === 'dark') preference = saved;
  } catch (_) { /* Restricted storage falls back to the system preference. */ }
  const applyTheme = () => {
    const theme = preference || (system.matches ? 'dark' : 'light');
    root.dataset.theme = theme;
    if (document.body?.classList.contains('guest-home')) document.body.dataset.homeTheme = theme;
    document.querySelectorAll('[data-site-theme-toggle], [data-home-theme-toggle]').forEach((button) => {
      button.hidden = false;
      button.setAttribute('aria-label', theme === 'dark' ? 'Use light theme' : 'Use dark theme');
      button.querySelector('[data-theme-icon], span').textContent = theme === 'dark' ? '☼' : '☾';
    });
  };
  applyTheme();
  system.addEventListener('change', applyTheme);
  document.addEventListener('DOMContentLoaded', () => {
    applyTheme();
    document.querySelectorAll('[data-site-theme-toggle], [data-home-theme-toggle]').forEach((button) => {
      button.addEventListener('click', () => {
        preference = root.dataset.theme === 'dark' ? 'light' : 'dark';
        try { localStorage.setItem('skillswap.interface.theme', preference); } catch (_) {}
        applyTheme();
      });
    });
    const menu = document.querySelector('[data-site-menu]');
    if (!menu) return;
    const compact = window.matchMedia('(max-width: 1199px)');
    menu.addEventListener('keydown', (event) => {
      if (event.key !== 'Escape') return;
      const account = event.target.closest('.account-menu');
      if (account && account.open) {
        event.stopPropagation();
        account.open = false;
        account.querySelector('summary').focus();
      } else if (compact.matches) {
        event.stopPropagation();
        menu.open = false;
        menu.querySelector('summary').focus();
      }
    }, {capture: true});
    document.addEventListener('click', (event) => {
      if (compact.matches && !menu.contains(event.target)) menu.open = false;
    });
    menu.querySelectorAll('a').forEach((link) => link.addEventListener('click', () => {
      if (compact.matches) menu.open = false;
    }));
  });
})();
