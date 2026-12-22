// Senza JavaScript si usa il pulsante «Mostra gli orari»; qui gli orari si aggiornano da soli.
const choice = document.getElementById('scelta');
const booking = document.getElementById('prenotazione');
const slots = document.getElementById('orari');
if (choice && booking && slots) {
  const button = choice.querySelector('button');
  let latest = 0;
  button.hidden = true;
  const update = async () => {
    const date = choice.elements.date.value;
    const covers = choice.elements.covers.value;
    booking.elements.date.value = date;
    booking.elements.covers.value = covers;
    const chosen = booking.querySelector('[name=time]:checked')?.value;
    const request = ++latest;
    if (!date || !covers) {
      slots.textContent = 'Scegli giorno e persone per vedere gli orari.';
      return;
    }
    try {
      const response = await fetch(`?${new URLSearchParams({ date, covers, solo: 'orari' })}`);
      if (!response.ok) throw new Error(response.status);
      const html = await response.text();
      if (request !== latest) return; // nel frattempo è cambiata la scelta
      slots.innerHTML = html;
      const same = [...slots.querySelectorAll('[name=time]:enabled')].find((input) => input.value === chosen);
      if (same) same.checked = true;
    } catch (error) {
      if (request === latest) {
        button.hidden = false;
        slots.textContent = 'Orari non caricati: controlla la connessione e premi «Mostra gli orari».';
      }
    }
  };
  choice.addEventListener('input', update);
  choice.addEventListener('submit', (event) => {
    if (button.hidden) { event.preventDefault(); update(); }
  });
}
