// Runs in the provider's sign-in window after it returns to Lodge. It is a file,
// not an inline script, because the site's security policy refuses inline ones.
(function () {
  var data = document.currentScript.dataset;
  if (!window.opener) return;
  window.opener.postMessage(JSON.parse(data.message), data.target);
  window.close();
})();
