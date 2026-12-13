FROM python:3.12-slim

WORKDIR /app

ENV PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1

# Runtime dependencies only; pytest/httpx live in requirements-dev.txt.
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

# Includes app/templates (Jinja UI) and app/static (CSS + Material JS).
COPY app ./app

# Storage permissions: a PVC mounted at /data/gmail-attachments hides the
# chowned directory baked into the image, and a fresh volume is typically
# root-owned, so UID 1000 could not create users/ inside it. Two supported
# setups:
#   1. Kubernetes: set securityContext.fsGroup: 1000 on the pod (optionally
#      fsGroupChangePolicy: OnRootMismatch) so the volume is group-writable
#      by the app user. The container then runs as UID 1000 throughout.
#   2. Any runtime: start the container as root (docker --user 0, or
#      runAsUser: 0). The entrypoint fixes ownership of the storage root
#      and its users/ subdirectory, then drops to UID/GID 1000 before
#      exec'ing the app, so the app itself never runs as root.
# The chown is deliberately not recursive (a large archive would make every
# start slow); pre-existing root-owned files inside the volume still need a
# one-off recursive chown.
RUN mkdir -p /data/gmail-attachments/users && chown -R 1000:1000 /data \
    && printf '%s\n' \
        '#!/bin/sh' \
        'set -eu' \
        'root="${STORAGE_ROOT:-/data/gmail-attachments}"' \
        'STORAGE_ROOT="$root"; export STORAGE_ROOT' \
        'mkdir -p "$root/users"' \
        'if [ "$(id -u)" = "0" ]; then' \
        '  chown 1000:1000 "$root" "$root/users"' \
        '  exec python3 -c "import os,sys; os.setgroups([]); os.setgid(1000); os.setuid(1000); os.execvp(sys.argv[1], sys.argv[1:])" "$@"' \
        'fi' \
        'exec "$@"' \
        > /usr/local/bin/gleaner-entrypoint \
    && chmod 755 /usr/local/bin/gleaner-entrypoint
USER 1000

EXPOSE 8000

ENTRYPOINT ["/usr/local/bin/gleaner-entrypoint"]
CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000"]
