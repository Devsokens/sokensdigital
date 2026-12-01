#!/bin/sh
set -e

python manage.py migrate --noinput

# Un seul processus, plusieurs threads : moins de mémoire sur l'instance
# gratuite (512 Mo), et un état partagé en mémoire (compteur de changements
# et cache local, voir core/performance.py). Les requêtes passent leur temps
# à attendre la base et les API externes : les threads suffisent.
exec gunicorn sokens_backend.wsgi:application \
    --bind "0.0.0.0:${PORT:-8000}" \
    --workers 1 \
    --worker-class gthread \
    --threads 8 \
    --timeout 120
