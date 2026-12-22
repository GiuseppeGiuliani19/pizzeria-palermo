# Pizzeria a Palermo: sito e gestionale

Un solo progetto Django per il sito che vedono i clienti e il gestionale che usa il locale.
Nome, indirizzo, prezzi, allergeni e recensioni di partenza sono **esempi inventati**: si cambiano tutti dal gestionale.

| Sito | Gestionale (`/gestione/`) |
|---|---|
| Home con stato aperto/chiuso | Giornata di oggi, persone sedute ora per ora, ultimi 30 giorni |
| Menù con prezzi, ricerca, filtro per allergeni | Piatti, categorie, esaurito con un clic, storico e aggiornamento dei prezzi, QR per i tavoli |
| Prenotazione con posti reali, codice, annullamento, calendario | Conferme, arrivi, mancati arrivi, telefonate, ricerca, WhatsApp, CSV, stampa |
| Recensioni, con «Visita verificata» | Approvazione e risposta |
| Contatti, orari, mappa, messaggi | Messaggi, orari, ferie, impostazioni |

## Avvio

    python -m venv .venv
    .venv\Scripts\activate                                 # Windows
    source .venv/bin/activate                              # Linux e macOS
    pip install -r requirements.txt
    python manage.py migrate
    python manage.py dati_iniziali --esempi                # senza --esempi: solo menù e orari
    python manage.py createsuperuser
    python manage.py runserver

Sito: <http://localhost:8000>. Gestionale: <http://localhost:8000/gestione/>.
Per dare l'accesso a un'altra persona: `/admin/` → Utenti, spuntando «Privilegi di staff».

Test: `python manage.py test --parallel`

## Regole delle prenotazioni

- Un tavolo occupa i posti per la durata media scelta nelle impostazioni; il sito non supera mai i posti prenotabili.
- Online si prenota solo fino a mezzanotte, anche se il locale chiude dopo.
- Il personale può superare posti e orari spuntando una casella.
- Con lo stesso telefono si tengono al massimo 3 prenotazioni online.

## Pubblicazione

Su un server Linux (`gunicorn` non funziona su Windows):

| Variabile | A cosa serve |
|---|---|
| `DJANGO_DEBUG=0` | Obbligatoria in produzione |
| `DJANGO_SECRET_KEY` | Chiave lunga e casuale, obbligatoria |
| `DJANGO_ALLOWED_HOSTS` | Dominio, per esempio `pizzeria.it` |
| `DJANGO_CSRF_ORIGINS` | Indirizzo con HTTPS, per esempio `https://pizzeria.it` |
| `BEHIND_PROXY=1` | Solo se davanti c'è un proxy che imposta `X-Forwarded-For` |
| `DB_PATH` | Posizione del database, su un disco che non si cancella |
| `EMAIL_HOST`, `EMAIL_PORT`, `EMAIL_USER`, `EMAIL_PASSWORD`, `EMAIL_FROM` | Facoltative: email di conferma |

    python manage.py migrate
    python manage.py collectstatic --noinput
    gunicorn config.wsgi --workers 2

Una volta al giorno: `python manage.py pulisci_dati` (toglie i dati personali scaduti) e una copia del file del database.

## Prima di aprire al pubblico

1. Correggi nome, contatti, orari, prezzi e **allergeni**: li deve verificare chi cucina.
2. Elimina prenotazioni e recensioni di esempio, oppure riparti da un database nuovo.
3. Fai rileggere l'informativa sulla privacy: è un testo base, non un parere legale.
