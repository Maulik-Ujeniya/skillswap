"use strict";
// Optional local suggestion only: never submit, infer consent, or change a session time.
(() => {
  const form = document.querySelector('[data-timezone-form]');
  if (!form) return;
  const button = form.querySelector('[data-detect-timezone]');
  const select = form.querySelector('[data-scheduling-timezone]');
  const status = form.querySelector('[data-timezone-status]');
  if (!button || !select || !status) return;
  button.hidden = false;
  button.addEventListener('click', () => {
    try {
      let detected = Intl.DateTimeFormat().resolvedOptions().timeZone;
      // Common browser alias; keep India's preferred label consistent with the fallback.
      if (detected === 'Asia/Calcutta') detected = 'Asia/Kolkata';
      if (!detected || !Array.from(select.options).some(option => option.value === detected)) {
        throw new Error('Unsupported timezone');
      }
      select.value = detected;
      status.textContent = `Your device suggests ${detected}. Review the selection, then choose Apply timezone. No session times have changed.`;
      select.focus();
    } catch (_) {
      status.textContent = 'A reliable device timezone is unavailable. Choose a timezone manually; your current selection has not changed.';
      select.focus();
    }
  });
})();
