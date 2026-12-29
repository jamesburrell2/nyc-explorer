/* explorer.js — shared utilities */

/**
 * Format a Unix timestamp as a relative "X ago" string.
 */
function relativeTime(ts) {
  const diff = Math.floor(Date.now() / 1000) - ts;
  if (diff < 60)  return diff + 's ago';
  if (diff < 3600) return Math.floor(diff / 60) + 'm ago';
  if (diff < 86400) return Math.floor(diff / 3600) + 'h ago';
  return Math.floor(diff / 86400) + 'd ago';
}

/**
 * Copy text to clipboard and briefly change button label.
 */
function copyToClipboard(text, btn) {
  navigator.clipboard.writeText(text).then(() => {
    const orig = btn.textContent;
    btn.textContent = 'Copied!';
    setTimeout(() => { btn.textContent = orig; }, 1500);
  });
}

/**
 * Live search: auto-submit when input looks like a complete hash/address/height.
 */
(function () {
  const input = document.querySelector('.search-input');
  if (!input) return;
  input.addEventListener('keyup', function () {
    const v = this.value.trim();
    // 64-char hex → submit immediately
    if (/^[0-9a-fA-F]{64}$/.test(v)) {
      this.form.submit();
    }
  });
})();
