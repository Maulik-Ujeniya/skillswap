"use strict";
// Keep shared progressive enhancements here; navigation works without JavaScript.
document.querySelectorAll('[data-responsive-nav]').forEach((menu) => {
  const mobile = window.matchMedia('(max-width: 1199px)');
  const update = () => { menu.open = !mobile.matches; };
  update(); mobile.addEventListener('change', update);
});
document.querySelectorAll('.account-menu').forEach((menu) => {
  menu.addEventListener('keydown', (event) => {
    if (event.key === 'Escape') { menu.open = false; menu.querySelector('summary').focus(); }
  });
  document.addEventListener('click', (event) => { if (!menu.contains(event.target)) menu.open = false; });
});
document.addEventListener('submit', (event) => {
  const form = event.target;
  if (form.method.toLowerCase() !== 'post') return;
  form.setAttribute('aria-busy', 'true');
  form.querySelectorAll('button[type="submit"]').forEach((button) => {
    button.dataset.originalLabel = button.textContent;
    button.textContent = 'Working…'; button.disabled = true;
  });
});
window.addEventListener('pageshow', () => {
  document.querySelectorAll('form[aria-busy]').forEach((form) => form.removeAttribute('aria-busy'));
  document.querySelectorAll('button[data-original-label]').forEach((button) => {
    button.textContent = button.dataset.originalLabel; button.disabled = false;
  });
});
