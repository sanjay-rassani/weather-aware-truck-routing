# Weather-Aware Truck Routing

React + Django app that compares three truck routes by forecast weather risk at each checkpoint's ETA, factoring in load weight, and recommends the safest one.

See [PLAN.md](PLAN.md) for requirements analysis, design decisions and milestones.

## Local development

Requirements: Python 3.12+, Node 20+.

```bash
cp .env.example .env            # then fill in MAPBOX_TOKEN and DJANGO_SECRET_KEY

# Backend (http://127.0.0.1:8000)
cd backend
python -m venv .venv && .venv/bin/pip install -r requirements.txt
.venv/bin/python manage.py runserver

# Frontend (http://localhost:5173, proxies /api to Django)
cd frontend
npm install
npm run dev
```

## Tests

```bash
cd backend && .venv/bin/python manage.py test
```
