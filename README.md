# Hospital Appointment System

Flask + SQLite web app with three roles: **patient** (register, book, cancel), **doctor** (daily schedule, mark complete) and **admin** (stats, add doctors/departments, cancel any booking).

## Database design
See `schema.sql`. Tables: `users` (role: patient/doctor/admin), `departments`, `doctors` (1:1 with a user), `appointments`.
A partial unique index `ux_active_slot` on `(doctor_id, date, slot) WHERE status <> 'cancelled'` makes double-booking impossible at the database level, even under concurrent requests.

```
users 1──1 doctors *──1 departments
users 1──* appointments *──1 doctors
```

## Run locally
```bash
python -m venv .venv && source .venv/bin/activate   # Windows: .venv\Scripts\activate
pip install -r requirements.txt -r requirements-dev.txt
python -m pytest            # run tests
flask --app app run --debug # http://127.0.0.1:5000
```
Demo logins (created on first run — change them before deploying):
| Role | Email | Password |
|---|---|---|
| Admin | admin@hospital.local | `admin123` (or `ADMIN_PASSWORD` env var) |
| Doctor | ravi@hospital.local | doctor123 |
| Patient | register on the site | |

## Security built in
Password hashing (PBKDF2 via Werkzeug), CSRF tokens on every POST, role checks on every protected route, parameterised SQL only, open-redirect protection on login, HttpOnly/SameSite cookies.

## Deploy
**Render (easiest):** push to GitHub → Render → New → Blueprint → select the repo (`render.yaml`). Set `ADMIN_PASSWORD`. SQLite needs a persistent disk, which is a paid Render feature; on the free tier the data resets on each deploy (fine for a demo).
**Docker:** `docker build -t hospital . && docker run -p 8000:8000 -v hospital-data:/data -e SECRET_KEY=... -e ADMIN_PASSWORD=... hospital`
**Any VPS/Heroku-style host:** `Procfile` is included (`gunicorn app:app`).

## Next steps
Move to PostgreSQL for production, add email/SMS reminders, doctor availability calendars, patient medical history, and password reset.
