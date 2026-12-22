document.addEventListener('submit', (event) => {
  const form = event.target;
  if (form.dataset.confirm && !window.confirm(form.dataset.confirm)) {
    event.preventDefault();
    return;
  }
  // Un secondo clic mentre la pagina carica non invia due volte
  if (form.method === 'post') {
    setTimeout(() => form.querySelectorAll('button').forEach((button) => { button.disabled = true; }), 0);
  }
});
// Tornando indietro nel browser i pulsanti devono funzionare di nuovo
window.addEventListener('pageshow', () => {
  document.querySelectorAll('form button:disabled').forEach((button) => { button.disabled = false; });
});
document.querySelectorAll('[data-print]').forEach((button) => button.addEventListener('click', () => window.print()));
