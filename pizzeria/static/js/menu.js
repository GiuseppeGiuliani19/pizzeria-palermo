const filters = document.getElementById('filtri');
if (filters) {
  const search = document.getElementById('cerca');
  const vegetarian = document.getElementById('vegetariano');
  const result = document.getElementById('risultati');
  const dishes = [...document.querySelectorAll('.dishes li')];
  const plain = (text) => text.normalize('NFD').replace(/[\u0300-\u036f]/g, '').toLowerCase();
  const texts = new Map(dishes.map((dish) => [dish, plain(
    dish.querySelector('h3').textContent + ' ' + (dish.querySelector('.dish-head + p:not(.muted)')?.textContent ?? ''))]));

  const apply = () => {
    const words = plain(search.value).split(/\s+/).filter(Boolean);
    const excluded = new Set([...filters.querySelectorAll('[name=allergene]:checked')].map((box) => box.value));
    let shown = 0;
    for (const dish of dishes) {
      const ok = words.every((word) => texts.get(dish).includes(word))
        && (!vegetarian.checked || dish.dataset.vegetarian === '1')
        && !dish.dataset.allergens.split(',').some((code) => excluded.has(code));
      dish.hidden = !ok;
      shown += ok;
    }
    document.querySelectorAll('.category').forEach((category) => {
      category.hidden = !category.querySelector('li:not([hidden])');
    });
    const active = words.length || vegetarian.checked || excluded.size;
    result.textContent = active ? `Piatti trovati: ${shown} su ${dishes.length}` : '';
  };
  filters.hidden = false;
  filters.addEventListener('input', apply);
  filters.addEventListener('submit', (event) => event.preventDefault());
  apply();
}
