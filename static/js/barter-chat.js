"use strict";
// Page-only enhancement. Messages stay in the normal CSRF-protected POST flow.
(() => {
  const form = document.querySelector('[data-chat-form]');
  if (!form) return;
  const input = form.querySelector('textarea[name="content"]');
  const send = form.querySelector('button[type="submit"]');
  const count = form.querySelector('[data-chat-count]');
  const feedback = form.querySelector('[data-chat-feedback]');
  const thread = document.querySelector('[data-chat-thread]');
  let submitting = false;
  const update = () => {
    const length = Array.from(input.value).length;
    count.textContent = `${length.toLocaleString()} / ${input.maxLength.toLocaleString()} characters`;
    send.disabled = submitting || !input.value.trim() || !input.validity.valid;
  };
  count.hidden = false;
  form.querySelector('[data-chat-keyboard]').hidden = false;
  input.addEventListener('input', () => { feedback.textContent = ''; update(); });
  input.addEventListener('keydown', (event) => {
    if (event.key !== 'Enter' || event.shiftKey || event.ctrlKey || event.altKey || event.metaKey || event.isComposing || event.keyCode === 229) return;
    event.preventDefault();
    if (!send.disabled) form.requestSubmit(send);
  });
  form.addEventListener('submit', (event) => {
    if (submitting || !input.value.trim() || !form.checkValidity()) {
      event.preventDefault();
      // Keep the shared submission indicator from locking an invalid form.
      event.stopPropagation();
      if (!submitting) {
        feedback.textContent = 'Write a message of up to 2,000 characters before sending.';
        input.focus();
      }
      return;
    }
    submitting = true;
    feedback.textContent = 'Sending your message…';
    update();
    // The shared script supplies the busy indicator; Django redirects after success.
  });
  document.querySelector('[data-chat-refresh]').addEventListener('click', (event) => {
    if (input.value && !window.confirm('Refreshing will discard your unsent message. Refresh conversation?')) event.preventDefault();
  });
  window.addEventListener('pageshow', (event) => {
    submitting = false;
    feedback.textContent = '';
    update();
    // Back/forward restores the reader's position. No polling or scroll listeners.
    if (!event.persisted) thread.scrollTop = thread.scrollHeight;
  });
  update();
  const errors = form.querySelector('.form-error-summary');
  if (errors) errors.focus();
})();
