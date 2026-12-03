# Plan: Gmail Attachment Cleaner → Webhook Server Migration (Gleaner)

## Structural changes (applied)
- `gleaner-web/` renamed to **`Gleaner/`**; webhook server lives inside `Gleaner/` (app/routers, auth, crypto, storage, mime, emailer, sync, templates, tests).
- `AttachmentCleaner/` recovered and archived at **`99_ARCHIVE/AttachmentCleaner/`**.
- `attachment-webhook-server/` does not exist; its content is in `Gleaner/`.

## Goal
Replace Google Drive storage in the existing Apps Script `AttachmentCleaner` with a self-hosted FastAPI webhook server (**Gleaner**) that stores attachments as ZIP files, generates non-expiring signed download URLs, sends notification emails with those URLs, stores `.eml` backups for rollback, and rewrites the original Gmail messages to contain only the download link instead of attachments. **Single shared server instance** — admin deploys once; users configure their Gmail account via web UI to use the shared instance.

## Current Context / Assumptions

**Existing Apps Script** (`/mnt/HDD1/dev/06-apps-script-google/99_ARCHIVE/AttachmentCleaner/`):
- `Code.gs` (32085 bytes, 811 lines) — main logic: searches Gmail for large attachments, backs up to Drive, strips attachments via Gmail API, trashes original
- `TestCore.gs` — unit tests for pure functions
- `Rollback.gs` — restore from .eml backups in Drive
- `appsscript.json` — manifest with Gmail API, Drive scopes, `script.external_request`
- `.clasp.json` — script ID: `1RPiI7vrTO5UW4y0VOyfqpQEaMnOqdtZCSc3hjcFk_lxWwJeMy_KMwxAP`
- CONFIG-driven: `MIN_ATTACHMENT_SIZE_MB`, `OLDER_THAN`, `BATCH_SIZE`, `MAX_RUNTIME_SECONDS`, `DRY_RUN`, `ZIP_ATTACHMENTS`
- Continuation state via `PropertiesService` (survives 6-min timeout)
- Hourly trigger via `setupTrigger()` / `runCleanerWithContinuation()`

**Webhook Server** (partially created at `/mnt/HDD1/dev/06-apps-script-google/Gleaner/`):
- `app/main.py` — FastAPI server with:
  - `POST /webhook/gmail-attachments` (HMAC auth) → saves attachments, creates ZIP, returns `{downloadUrl, zipSize, attachmentCount}`
  - `GET /download/{id}?sig={hmac}` — signed URL download
  - `GET /` — dashboard UI (Jinja2 templates needed)
  - `GET /api/downloads` — JSON list
  - SMTP email notification with download link
  - Non-expiring HMAC-signed URLs (`SIGNING_SECRET`)
- Missing: `templates/dashboard.html`, `Dockerfile`, `docker-compose.yml`, Helm chart, `requirements.txt`

**Key constraints**:
- Apps Script 6-min execution limit → must use continuation state + small batches
- `UrlFetchApp` ~30 MB payload limit → base64 attachments bloat 33%
- Fire-and-forget webhook option needed to avoid timeout

## Architecture / Proposed Approach

1. **Webhook Server (Gleaner)**: Single shared FastAPI app with user management. Admin deploys once to k3s via Helm. Users register via web UI, provide Gmail OAuth credentials, and configure processing rules. Server stores per-user: webhook credentials, signing secret, SMTP settings, Gmail tokens, attachment storage.
2. **Apps Script (AttachmentCleaner)**: Shared template script. Each user copies the script to their own Google account, runs `setupUserConfig()` once with their personal webhook credentials (provided by Gleaner UI), then enables the hourly trigger.
3. **Testing**: TDD — create test mail with attachments → run `dryRun()` → verify webhook receives → verify Gmail message rewritten with link → verify download works.

## Step-by-Step Tasks

### Phase 1: Complete Webhook Server

#### Task 1.1: Create Jinja2 Dashboard Template
**File**: `/mnt/HDD1/dev/06-apps-script-google/Gleaner/app/templates/dashboard.html`
**Content**: Bootstrap 5 table with columns: Date, Subject, Sender, Attachments, Size, Download Link, Created. Responsive, dark mode support.

```html
<!DOCTYPE html>
<html lang="nl">
<head>
  <meta charset="UTF-8">
  <meta name="viewport" content="width=device-width, initial-scale=1.0">
  <title>{{ title }}</title>
  <link href="https://cdn.jsdelivr.net/npm/bootstrap@5.3.2/dist/css/bootstrap.min.css" rel="stylesheet">
  <style>
    :root { --bs-body-bg: #1a1a2e; --bs-body-color: #eaeaea; }
    .table-dark { --bs-table-bg: #16213e; }
    .badge-bg { background: #0f3460; }
  </style>
</head>
<body class="bg-dark text-light">
<div class="container py-4">
  <div class="d-flex justify-content-between align-items-center mb-4">
    <h1>{{ title }}</h1>
    <div class="text-end">
      <div class="badge bg-primary badge-bg">Total: {{ total_count }} emails</div>
      <div class="badge bg-info badge-bg mt-1">{{ "%.2f"|format(total_size_mb) }} MB</div>
      <div class="badge bg-success badge-bg mt-1">{{ total_attachments }} attachments</div>
    </div>
  </div>
  <div class="table-responsive">
    <table class="table table-dark table-hover table-striped">
      <thead>
        <tr>
          <th>Date</th>
          <th>Subject</th>
          <th>Sender</th>
          <th>Attachments</th>
          <th>Size</th>
          <th>Download</th>
          <th>Archived</th>
        </tr>
      </thead>
      <tbody>
        {% for item in items %}
        <tr>
          <td>{{ item.date[:10] }}</td>
          <td>{{ item.subject }}</td>
          <td>{{ item.sender }}</td>
          <td><span class="badge bg-secondary">{{ item.attachmentCount }}</span></td>
          <td>{{ "%.2f"|format(item.zipSize / 1024 / 1024) }} MB</td>
          <td><a href="{{ item.downloadUrl }}" class="btn btn-sm btn-outline-primary" target="_blank">Download</a></td>
          <td class="text-muted small">{{ item.createdAt[:19].replace('T', ' ') }}</td>
        </tr>
        {% endfor %}
      </tbody>
    </table>
  </div>
  {% if items|length == 0 %}
  <div class="text-center text-muted py-5">No attachments archived yet.</div>
  {% endif %}
</div>
</body>
</html>
```

**Verify**: `ls -la app/templates/dashboard.html` → file exists.

#### Task 1.2: Create Requirements & Dockerfile
**File**: `/mnt/HDD1/dev/06-apps-script-google/Gleaner/app/requirements.txt`
```
fastapi==0.109.0
uvicorn[standard]==0.27.0
pydantic==2.5.3
pydantic[email]==2.5.3
jinja2==3.1.3
python-multipart==0.0.6
sqlalchemy==2.0.25
alembic==1.13.1
python-jose[cryptography]==3.3.0
passlib[bcrypt]==1.7.4
httpx==0.26.0
google-auth==2.25.2
google-auth-oauthlib==1.2.0
google-auth-httplib2==0.2.0
```

**File**: `/mnt/HDD1/dev/06-apps-script-google/Gleaner/app/Dockerfile`
```dockerfile
FROM python:3.11-slim
WORKDIR /app
ENV PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1
RUN apt-get update && apt-get install -y --no-install-recommends ca-certificates && rm -rf /var/lib/apt/lists/*
COPY requirements.txt .
RUN pip install -r requirements.txt
COPY . .
EXPOSE 8000
CMD ["python", "main.py"]
```

**Verify**: `cd app && docker build -t attachment-webhook:test .` → succeeds.

#### Task 1.3: Create docker-compose.yml for Local Dev
**File**: `/mnt/HDD1/dev/06-apps-script-google/Gleaner/docker-compose.yml`
```yaml
version: '3.8'
services:
  webhook:
    build: ./app
    container_name: Gleanerhook
    environment:
      - HOST=0.0.0.0
      - PORT=8000
      - WEBHOOK_SECRET=${WEBHOOK_SECRET:-dev-secret-change-me}
      - SIGNING_SECRET=${SIGNING_SECRET:-dev-signing-change-me}
      - STORAGE_ROOT=/data/gmail-attachments
      - PUBLIC_BASE_URL=http://localhost:8000
      - SMTP_HOST=${SMTP_HOST:-localhost}
      - SMTP_PORT=${SMTP_PORT:-25}
      - SMTP_USER=${SMTP_USER}
      - SMTP_PASSWORD=${SMTP_PASSWORD}
      - SMTP_TLS=${SMTP_TLS:-false}
      - SMTP_FROM=${SMTP_FROM:-noreply@example.com}
      - SMTP_FROM_NAME=${SMTP_FROM_NAME:-Gleaner}
      - RETENTION_DAYS=0
    volumes:
      - ./data:/data/gmail-attachments
    ports:
      - "8000:8000"
    restart: unless-stopped
    healthcheck:
      test: ["CMD", "curl", "-f", "http://localhost:8000/health"]
      interval: 30s
      timeout: 10s
      retries: 3
```

**Verify**: `docker-compose up -d && curl localhost:8000/health` → `{"status":"ok"}`.

#### Task 1.4: Create Helm Chart
**Dir**: `/mnt/HDD1/dev/06-apps-script-google/Gleaner/helm/attachment-webhook/`

**File**: `Chart.yaml`
```yaml
apiVersion: v2
name: attachment-webhook
description: Gmail Attachment Webhook Server
version: 1.0.0
appVersion: "1.0.0"
```

**File**: `values.yaml`
```yaml
replicaCount: 1
image:
  repository: Gleanerhook
  tag: latest
  pullPolicy: IfNotPresent
service:
  type: ClusterIP
  port: 8000
ingress:
  enabled: true
  className: traefik
  annotations:
    cert-manager.io/cluster-issuer: letsencrypt-prod
  hosts:
    - host: gleaner.aldof.duckdns.org
      paths:
        - path: /
          pathType: Prefix
  tls:
    - secretName: Gleanerhook-tls
      hosts:
        - gleaner.aldof.duckdns.org
env:
  WEBHOOK_SECRET: ""
  SIGNING_SECRET: ""
  STORAGE_ROOT: /data/gmail-attachments
  PUBLIC_BASE_URL: "https://gleaner.aldof.duckdns.org"
  SMTP_HOST: ""
  SMTP_PORT: "25"
  SMTP_USER: ""
  SMTP_PASSWORD: ""
  SMTP_TLS: "false"
  SMTP_FROM: "noreply@aldof.duckdns.org"
  SMTP_FROM_NAME: "Gleaner"
  RETENTION_DAYS: "0"
persistence:
  enabled: true
  size: 10Gi
  storageClass: longhorn
resources: {}
nodeSelector: {}
tolerations: []
affinity: {}
```

**File**: `templates/deployment.yaml`
```yaml
apiVersion: apps/v1
kind: Deployment
metadata:
  name: {{ include "attachment-webhook.fullname" . }}
  labels: {{- include "attachment-webhook.labels" . | nindent 4 }}
spec:
  replicas: {{ .Values.replicaCount }}
  selector:
    matchLabels: {{- include "attachment-webhook.selectorLabels" . | nindent 6 }}
  template:
    metadata:
      labels: {{- include "attachment-webhook.selectorLabels" . | nindent 8 }}
    spec:
      containers:
        - name: {{ .Chart.Name }}
          image: "{{ .Values.image.repository }}:{{ .Values.image.tag }}"
          imagePullPolicy: {{ .Values.image.pullPolicy }}
          ports:
            - name: http
              containerPort: 8000
              protocol: TCP
          env:
            - name: HOST
              value: "0.0.0.0"
            - name: PORT
              value: "8000"
            - name: WEBHOOK_SECRET
              valueFrom:
                secretKeyRef:
                  name: attachment-webhook-secrets
                  key: webhook-secret
            - name: SIGNING_SECRET
              valueFrom:
                secretKeyRef:
                  name: attachment-webhook-secrets
                  key: signing-secret
            - name: STORAGE_ROOT
              value: {{ .Values.env.STORAGE_ROOT }}
            - name: PUBLIC_BASE_URL
              value: {{ .Values.env.PUBLIC_BASE_URL }}
            - name: SMTP_HOST
              value: {{ .Values.env.SMTP_HOST }}
            - name: SMTP_PORT
              value: {{ .Values.env.SMTP_PORT }}
            - name: SMTP_USER
              value: {{ .Values.env.SMTP_USER }}
            - name: SMTP_PASSWORD
              value: {{ .Values.env.SMTP_PASSWORD }}
            - name: SMTP_TLS
              value: {{ .Values.env.SMTP_TLS }}
            - name: SMTP_FROM
              value: {{ .Values.env.SMTP_FROM }}
            - name: SMTP_FROM_NAME
              value: {{ .Values.env.SMTP_FROM_NAME }}
            - name: RETENTION_DAYS
              value: {{ .Values.env.RETENTION_DAYS }}
          volumeMounts:
            - name: storage
              mountPath: {{ .Values.env.STORAGE_ROOT }}
          livenessProbe:
            httpGet:
              path: /health
              port: http
            initialDelaySeconds: 10
            periodSeconds: 30
          readinessProbe:
            httpGet:
              path: /health
              port: http
            initialDelaySeconds: 5
            periodSeconds: 10
          resources: {{- toYaml .Values.resources | nindent 12 }}
      volumes:
        - name: storage
          persistentVolumeClaim:
            claimName: {{ include "attachment-webhook.fullname" . }}-pvc
      {{- with .Values.nodeSelector }}
      nodeSelector: {{- toYaml . | nindent 8 }}
      {{- end }}
      {{- with .Values.affinity }}
      affinity: {{- toYaml . | nindent 8 }}
      {{- end }}
      {{- with .Values.tolerations }}
      tolerations: {{- toYaml . | nindent 8 }}
      {{- end }}
```

**File**: `templates/service.yaml`
```yaml
apiVersion: v1
kind: Service
metadata:
  name: {{ include "attachment-webhook.fullname" . }}
  labels: {{- include "attachment-webhook.labels" . | nindent 4 }}
spec:
  type: {{ .Values.service.type }}
  ports:
    - port: {{ .Values.service.port }}
      targetPort: http
      protocol: TCP
      name: http
  selector: {{- include "attachment-webhook.selectorLabels" . | nindent 4 }}
```

**File**: `templates/pvc.yaml`
```yaml
apiVersion: v1
kind: PersistentVolumeClaim
metadata:
  name: {{ include "attachment-webhook.fullname" . }}-pvc
  labels: {{- include "attachment-webhook.labels" . | nindent 4 }}
spec:
  accessModes:
    - ReadWriteOnce
  resources:
    requests:
      storage: {{ .Values.persistence.size }}
  {{- if .Values.persistence.storageClass }}
  storageClassName: {{ .Values.persistence.storageClass }}
  {{- end }}
```

**File**: `templates/ingress.yaml`
```yaml
{{- if .Values.ingress.enabled }}
apiVersion: networking.k8s.io/v1
kind: Ingress
metadata:
  name: {{ include "attachment-webhook.fullname" . }}
  labels: {{- include "attachment-webhook.labels" . | nindent 4 }}
  annotations: {{- toYaml .Values.ingress.annotations | nindent 4 }}
spec:
  ingressClassName: {{ .Values.ingress.className }}
  tls: {{- toYaml .Values.ingress.tls | nindent 4 }}
  rules:
    {{- range .Values.ingress.hosts }}
    - host: {{ .host }}
      http:
        paths:
          {{- range .paths }}
          - path: {{ .path }}
            pathType: {{ .pathType }}
            backend:
              service:
                name: {{ include "attachment-webhook.fullname" $ }}
                port:
                  number: {{ $.Values.service.port }}
          {{- end }}
    {{- end }}
{{- end }}
```

**File**: `templates/_helpers.tpl`
```yaml
{{- define "attachment-webhook.fullname" -}}
{{- if .Values.fullnameOverride }}
{{- .Values.fullnameOverride | trunc 63 | trimSuffix "-" }}
{{- else }}
{{- $name := default .Chart.Name .Values.nameOverride }}
{{- if contains $name .Release.Name }}
{{- .Release.Name | trunc 63 | trimSuffix "-" }}
{{- else }}
{{- printf "%s-%s" .Release.Name $name | trunc 63 | trimSuffix "-" }}
{{- end }}
{{- end }}
{{- end }}

{{- define "attachment-webhook.labels" -}}
helm.sh/chart: {{ .Chart.Name }}-{{ .Chart.Version }}
{{ include "attachment-webhook.fullname" . }}
app.kubernetes.io/managed-by: {{ .Release.Service }}
app.kubernetes.io/instance: {{ .Release.Name }}
{{- end }}

{{- define "attachment-webhook.selectorLabels" -}}
app.kubernetes.io/name: {{ include "attachment-webhook.fullname" . }}
app.kubernetes.io/instance: {{ .Release.Name }}
{{- end }}
```

**File**: `templates/secret.yaml` (template — user fills values)
```yaml
apiVersion: v1
kind: Secret
metadata:
  name: attachment-webhook-secrets
  labels: {{- include "attachment-webhook.labels" . | nindent 4 }}
type: Opaque
stringData:
  webhook-secret: {{ .Values.env.WEBHOOK_SECRET | quote }}
  signing-secret: {{ .Values.env.SIGNING_SECRET | quote }}
  smtp-password: {{ .Values.env.SMTP_PASSWORD | quote }}
```

**Verify**: `helm lint helm/attachment-webhook && helm template test helm/attachment-webhook` → renders without error.

#### Task 1.5: Add User Models & Database (SQLAlchemy)
**File**: `/mnt/HDD1/dev/06-apps-script-google/Gleaner/app/models.py`
```python
"""SQLAlchemy models for multi-user Gleaner."""
import enum
import secrets
from datetime import datetime
from typing import Optional
from sqlalchemy import Column, Integer, String, DateTime, Boolean, Text, Enum, ForeignKey, Index
from sqlalchemy.orm import relationship, declarative_base

Base = declarative_base()


class UserRole(str, enum.Enum):
    ADMIN = "admin"
    USER = "user"


class User(Base):
    __tablename__ = "users"
    id = Column(Integer, primary_key=True)
    email = Column(String(255), unique=True, nullable=False, index=True)
    hashed_password = Column(String(255), nullable=False)
    role = Column(Enum(UserRole), default=UserRole.USER, nullable=False)
    is_active = Column(Boolean, default=True)
    created_at = Column(DateTime, default=datetime.utcnow)
    last_login = Column(DateTime, nullable=True)

    # Gmail OAuth
    gmail_refresh_token = Column(Text, nullable=True)
    gmail_access_token = Column(Text, nullable=True)
    gmail_token_expiry = Column(DateTime, nullable=True)
    gmail_user_id = Column(String(255), nullable=True)  # Gmail user ID

    # Per-user processing config
    min_attachment_size_mb = Column(Integer, default=10)
    older_than = Column(String(20), default="1y")
    min_total_size_mb = Column(Integer, default=10)
    batch_size = Column(Integer, default=5)
    webhook_async = Column(Boolean, default=True)
    zip_attachments = Column(Boolean, default=True)
    dry_run = Column(Boolean, default=False)
    trash_messages = Column(Boolean, default=True)

    # Relations
    api_keys = relationship("APIKey", back_populates="user", cascade="all, delete-orphan")
    attachments = relationship("AttachmentRecord", back_populates="user", cascade="all, delete-orphan")

    def generate_api_key(self, name: str = "default") -> "APIKey":
        key = f"glnr_{secrets.token_urlsafe(32)}"
        api_key = APIKey(user_id=self.id, key_hash=hash_api_key(key), name=name, key_prefix=key[:12])
        return api_key


class APIKey(Base):
    __tablename__ = "api_keys"
    id = Column(Integer, primary_key=True)
    user_id = Column(Integer, ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    key_hash = Column(String(64), nullable=False)  # SHA256
    key_prefix = Column(String(12), nullable=False, index=True)  # For identification
    name = Column(String(100), default="default")
    is_active = Column(Boolean, default=True)
    created_at = Column(DateTime, default=datetime.utcnow)
    last_used = Column(DateTime, nullable=True)

    user = relationship("User", back_populates="api_keys")


class AttachmentRecord(Base):
    __tablename__ = "attachments"
    id = Column(Integer, primary_key=True)
    user_id = Column(Integer, ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    thread_id = Column(String(100), nullable=False)
    message_id = Column(String(100), nullable=False)
    subject = Column(String(500))
    sender = Column(String(255))
    date = Column(DateTime)
    download_id = Column(String(200), unique=True, nullable=False, index=True)  # Folder name
    zip_size = Column(Integer)
    attachment_count = Column(Integer)
    eml_stored = Column(Boolean, default=False)
    created_at = Column(DateTime, default=datetime.utcnow)

    user = relationship("User", back_populates="attachments")

    __table_args__ = (Index("ix_attachments_user_date", "user_id", "date"),)


def hash_api_key(key: str) -> str:
    import hashlib
    return hashlib.sha256(key.encode()).hexdigest()


def verify_api_key(key: str, key_hash: str) -> bool:
    return hash_api_key(key) == key_hash
```

**File**: `/mnt/HDD1/dev/06-apps-script-google/Gleaner/app/database.py`
```python
"""Database setup and session management."""
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker, Session
from contextlib import contextmanager
import os

from models import Base

DATABASE_URL = os.getenv("DATABASE_URL", "sqlite:///./gleaner.db")

engine = create_engine(DATABASE_URL, connect_args={"check_same_thread": False} if "sqlite" in DATABASE_URL else {})
SessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=engine)


def init_db():
    Base.metadata.create_all(bind=engine)


@contextmanager
def get_db() -> Session:
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()


def get_db_sync() -> Session:
    """For use in non-context-manager contexts (e.g., background tasks)."""
    return SessionLocal()
```

**Verify**: `cd app && python -c "from models import Base, User; from database import init_db; init_db(); print('DB initialized')"`

#### Task 1.6: Add Authentication (JWT, Login/Register, API Key Auth)
**File**: `/mnt/HDD1/dev/06-apps-script-google/Gleaner/app/auth.py`
```python
"""Authentication utilities: JWT tokens, password hashing, API key verification."""
from datetime import datetime, timedelta
from typing import Optional
from jose import jwt, JWTError
from passlib.context import CryptContext
from fastapi import Depends, HTTPException, Header, Request
from sqlalchemy.orm import Session

from database import get_db
from models import User, APIKey, hash_api_key, verify_api_key

SECRET_KEY = os.getenv("JWT_SECRET", "change-me-in-production")
ALGORITHM = "HS256"
ACCESS_TOKEN_EXPIRE_MINUTES = 60 * 24 * 30  # 30 days

pwd_context = CryptContext(schemes=["bcrypt"], deprecated="auto")


def hash_password(password: str) -> str:
    return pwd_context.hash(password)


def verify_password(plain: str, hashed: str) -> bool:
    return pwd_context.verify(plain, hashed)


def create_access_token(data: dict, expires_delta: Optional[timedelta] = None) -> str:
    to_encode = data.copy()
    expire = datetime.utcnow() + (expires_delta or timedelta(minutes=ACCESS_TOKEN_EXPIRE_MINUTES))
    to_encode.update({"exp": expire})
    return jwt.encode(to_encode, SECRET_KEY, algorithm=ALGORITHM)


def decode_token(token: str) -> Optional[dict]:
    try:
        return jwt.decode(token, SECRET_KEY, algorithms=[ALGORITHM])
    except JWTError:
        return None


# --- FastAPI Dependencies ---

async def get_current_user(
    request: Request,
    authorization: Optional[str] = Header(None),
    db: Session = Depends(get_db)
) -> User:
    """Get current user from JWT cookie or Authorization header."""
    token = None
    if authorization and authorization.startswith("Bearer "):
        token = authorization[7:]
    elif "access_token" in request.cookies:
        token = request.cookies["access_token"]

    if not token:
        raise HTTPException(401, "Not authenticated")

    payload = decode_token(token)
    if not payload or "sub" not in payload:
        raise HTTPException(401, "Invalid token")

    user = db.query(User).filter(User.id == payload["sub"]).first()
    if not user or not user.is_active:
        raise HTTPException(401, "User not found or inactive")

    return user


async def get_current_user_optional(
    request: Request,
    authorization: Optional[str] = Header(None),
    db: Session = Depends(get_db)
) -> Optional[User]:
    """Optional auth — returns None if not logged in."""
    try:
        return await get_current_user(request, authorization, db)
    except HTTPException:
        return None


async def verify_webhook_api_key(
    authorization: str = Header(...),
    db: Session = Depends(get_db)
) -> User:
    """Verify webhook API key (for Apps Script calls). Format: 'Bearer glnr_xxx'"""
    if not authorization.startswith("Bearer "):
        raise HTTPException(401, "Missing Bearer token")

    api_key = authorization[7:]
    if not api_key.startswith("glnr_"):
        raise HTTPException(401, "Invalid API key format")

    key_hash = hash_api_key(api_key)
    api_key_obj = db.query(APIKey).filter(APIKey.key_hash == key_hash, APIKey.is_active == True).first()

    if not api_key_obj:
        raise HTTPException(403, "Invalid or revoked API key")

    # Update last_used
    api_key_obj.last_used = datetime.utcnow()
    db.commit()

    user = db.query(User).filter(User.id == api_key_obj.user_id, User.is_active == True).first()
    if not user:
        raise HTTPException(403, "User inactive")

    return user
```

**File**: `/mnt/HDD1/dev/06-apps-script-google/Gleaner/app/routes_auth.py`
```python
"""Auth routes: register, login, logout, API key management."""
from fastapi import APIRouter, Depends, HTTPException, Request, Response, Form
from fastapi.responses import HTMLResponse, RedirectResponse
from sqlalchemy.orm import Session
from pydantic import BaseModel, EmailStr

from database import get_db
from models import User
from auth import hash_password, verify_password, create_access_token, get_current_user, get_current_user_optional

router = APIRouter(prefix="/auth", tags=["auth"])


class RegisterRequest(BaseModel):
    email: EmailStr
    password: str


class LoginRequest(BaseModel):
    email: EmailStr
    password: str


class APIKeyResponse(BaseModel):
    key: str  # Only returned once on creation
    prefix: str
    name: str


@router.get("/register", response_class=HTMLResponse)
async def register_page(request: Request):
    return templates.TemplateResponse("register.html", {"request": request})


@router.post("/register")
async def register(request: Request, response: Response, email: str = Form(...), password: str = Form(...), db: Session = Depends(get_db)):
    if db.query(User).filter(User.email == email).first():
        raise HTTPException(400, "Email already registered")

    user = User(email=email, hashed_password=hash_password(password))
    db.add(user)
    db.commit()
    db.refresh(user)

    # Create default API key
    api_key_obj = user.generate_api_key("default")
    db.add(api_key_obj)
    db.commit()

    # Log in
    token = create_access_token({"sub": user.id})
    response.set_cookie("access_token", token, httponly=True, secure=True, samesite="lax", max_age=60*60*24*30)
    return RedirectResponse(url="/", status_code=302)


@router.get("/login", response_class=HTMLResponse)
async def login_page(request: Request):
    return templates.TemplateResponse("login.html", {"request": request})


@router.post("/login")
async def login(request: Request, response: Response, email: str = Form(...), password: str = Form(...), db: Session = Depends(get_db)):
    user = db.query(User).filter(User.email == email).first()
    if not user or not verify_password(password, user.hashed_password):
        raise HTTPException(401, "Invalid credentials")

    user.last_login = datetime.utcnow()
    db.commit()

    token = create_access_token({"sub": user.id})
    response.set_cookie("access_token", token, httponly=True, secure=True, samesite="lax", max_age=60*60*24*30)
    return RedirectResponse(url="/", status_code=302)


@router.post("/logout")
async def logout(response: Response):
    response.delete_cookie("access_token")
    return RedirectResponse(url="/auth/login", status_code=302)


@router.get("/me/apikeys")
async def list_api_keys(user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    return [{"prefix": k.key_prefix, "name": k.name, "created_at": k.created_at, "last_used": k.last_used} for k in user.api_keys]


@router.post("/me/apikeys", response_model=APIKeyResponse)
async def create_api_key(name: str = Form("default"), user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    api_key_obj = user.generate_api_key(name)
    db.add(api_key_obj)
    db.commit()
    # Return full key ONLY this once
    return {"key": f"glnr_{api_key_obj.key_prefix}{'x'*32}", "prefix": api_key_obj.key_prefix, "name": api_key_obj.name}


@router.delete("/me/apikeys/{prefix}")
async def revoke_api_key(prefix: str, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    key = db.query(APIKey).filter(APIKey.key_prefix == prefix, APIKey.user_id == user.id).first()
    if not key:
        raise HTTPException(404, "API key not found")
    key.is_active = False
    db.commit()
    return {"ok": True}
```

**Verify**: `cd app && python -c "from auth import hash_password, verify_password; h=hash_password('test'); assert verify_password('test', h); print('Auth OK')"`

#### Task 1.7: Add Gmail OAuth Integration
**File**: `/mnt/HDD1/dev/06-apps-script-google/Gleaner/app/gmail_oauth.py`
```python
"""Gmail OAuth2 flow for per-user Gmail API access."""
import os
import json
from datetime import datetime, timedelta
from google_auth_oauthlib.flow import Flow
from google.oauth2.credentials import Credentials
from google.auth.transport.requests import Request as GoogleRequest
from sqlalchemy.orm import Session

from models import User

SCOPES = [
    "https://www.googleapis.com/auth/gmail.modify",
    "https://www.googleapis.com/auth/gmail.readonly",
]

CLIENT_CONFIG = {
    "web": {
        "client_id": os.getenv("GOOGLE_CLIENT_ID"),
        "client_secret": os.getenv("GOOGLE_CLIENT_SECRET"),
        "auth_uri": "https://accounts.google.com/o/oauth2/auth",
        "token_uri": "https://oauth2.googleapis.com/token",
        "redirect_uris": [os.getenv("OAUTH_REDIRECT_URI", "https://gleaner.aldof.duckdns.org/auth/gmail/callback")],
    }
}


def get_oauth_flow(state: str = None) -> Flow:
    flow = Flow.from_client_config(
        CLIENT_CONFIG,
        scopes=SCOPES,
        state=state,
        redirect_uri=CLIENT_CONFIG["web"]["redirect_uris"][0],
    )
    return flow


def get_authorization_url(user_id: int) -> str:
    flow = get_oauth_flow(state=str(user_id))
    auth_url, _ = flow.authorization_url(
        access_type="offline",
        include_granted_scopes="true",
        prompt="consent",
    )
    return auth_url


def exchange_code_for_tokens(code: str, state: str) -> Credentials:
    flow = get_oauth_flow(state=state)
    flow.fetch_token(code=code)
    return flow.credentials


def save_gmail_tokens(user: User, credentials: Credentials, db: Session):
    user.gmail_refresh_token = credentials.refresh_token
    user.gmail_access_token = credentials.token
    user.gmail_token_expiry = credentials.expiry
    # Get Gmail user ID
    from googleapiclient.discovery import build
    service = build("gmail", "v1", credentials=credentials)
    profile = service.users().getProfile(userId="me").execute()
    user.gmail_user_id = profile["emailAddress"]
    db.commit()


def get_valid_gmail_credentials(user: User) -> Optional[Credentials]:
    if not user.gmail_refresh_token:
        return None

    credentials = Credentials(
        token=user.gmail_access_token,
        refresh_token=user.gmail_refresh_token,
        token_uri=CLIENT_CONFIG["web"]["token_uri"],
        client_id=CLIENT_CONFIG["web"]["client_id"],
        client_secret=CLIENT_CONFIG["web"]["client_secret"],
        scopes=SCOPES,
        expiry=user.gmail_token_expiry,
    )

    if credentials.expired and credentials.refresh_token:
        credentials.refresh(GoogleRequest())
        # Update stored tokens
        user.gmail_access_token = credentials.token
        user.gmail_token_expiry = credentials.expiry
        # Note: caller should commit

    return credentials
```

**File**: `/mnt/HDD1/dev/06-apps-script-google/Gleaner/app/routes_gmail.py`
```python
"""Gmail OAuth routes."""
from fastapi import APIRouter, Depends, HTTPException, Request, Query
from fastapi.responses import RedirectResponse
from sqlalchemy.orm import Session

from database import get_db
from models import User
from auth import get_current_user
from gmail_oauth import get_authorization_url, exchange_code_for_tokens, save_gmail_tokens

router = APIRouter(prefix="/auth/gmail", tags=["gmail-oauth"])


@router.get("/connect")
async def gmail_connect(user: User = Depends(get_current_user)):
    auth_url = get_authorization_url(user.id)
    return RedirectResponse(url=auth_url)


@router.get("/callback")
async def gmail_callback(request: Request, code: str = Query(...), state: str = Query(...), db: Session = Depends(get_db)):
    user_id = int(state)
    user = db.query(User).filter(User.id == user_id).first()
    if not user:
        raise HTTPException(404, "User not found")

    credentials = exchange_code_for_tokens(code, state)
    save_gmail_tokens(user, credentials, db)

    return RedirectResponse(url="/settings?gmail=connected")


@router.post("/disconnect")
async def gmail_disconnect(user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    user.gmail_refresh_token = None
    user.gmail_access_token = None
    user.gmail_token_expiry = None
    user.gmail_user_id = None
    db.commit()
    return {"ok": True}
```

**Verify**: Set `GOOGLE_CLIENT_ID`, `GOOGLE_CLIENT_SECRET`, `OAUTH_REDIRECT_URI` env vars → visit `/auth/gmail/connect` → completes OAuth flow.

#### Task 1.8: Update Webhook Endpoint for Per-User API Key Auth
**File**: `/mnt/HDD1/dev/06-apps-script-google/Gleaner/app/main.py`
**Changes**:
1. Replace global `WEBHOOK_SECRET` with `verify_webhook_api_key` dependency
2. Store attachments per-user (user_id from API key)
3. Use user's config (min sizes, batch size, etc.)
4. Return user-specific signed URLs

**Key changes in `receive_attachments`**:
```python
@app.post("/webhook/gmail-attachments", response_model=WebhookResponse)
async def receive_attachments(
    payload: WebhookPayload,
    user: User = Depends(verify_webhook_api_key),  # Per-user auth
    db: Session = Depends(get_db)
):
    # Use user's config
    # Store with user_id
    # Generate download URL with user context
    # Save AttachmentRecord to DB
```

**New endpoint for rollback**:
```python
@app.get("/api/eml/{download_id}")
async def get_eml_backup(download_id: str, user: User = Depends(verify_webhook_api_key), db: Session = Depends(get_db)):
    record = db.query(AttachmentRecord).filter(
        AttachmentRecord.download_id == download_id,
        AttachmentRecord.user_id == user.id
    ).first()
    if not record or not record.eml_stored:
        raise HTTPException(404, "EML backup not found")
    # Return .eml file from storage
```

**Verify**: `curl -H "Authorization: Bearer glnr_xxx" -d @payload.json https://gleaner.aldof.duckdns.org/webhook/gmail-attachments` → 200 with downloadUrl

#### Task 1.9: Add Admin/User UI Templates
**Files** in `/mnt/HDD1/dev/06-apps-script-google/Gleaner/app/templates/`:
- `base.html` — base template with nav, auth state
- `login.html` — login form
- `register.html` — registration form
- `settings.html` — user settings: Gmail OAuth connect, API keys, processing config (min sizes, batch size, async mode)
- `dashboard.html` — updated to show only current user's attachments
- `admin/users.html` — admin: list users, toggle active, view stats

**Key settings.html features**:
```html
<!-- Gmail OAuth status -->
{% if user.gmail_user_id %}
  <div class="alert alert-success">Gmail connected as {{ user.gmail_user_id }} <a href="/auth/gmail/disconnect" class="btn btn-sm btn-outline-danger">Disconnect</a></div>
{% else %}
  <a href="/auth/gmail/connect" class="btn btn-primary">Connect Gmail</a>
{% endif %}

<!-- API Keys -->
<h4>API Keys (for Apps Script)</h4>
<form method="post" action="/auth/me/apikeys">
  <input name="name" placeholder="Key name (e.g., 'work-script')">
  <button type="submit">Create Key</button>
</form>
<!-- Show created key ONCE with copy button -->

<!-- Processing Config -->
<form method="post" action="/settings/config">
  <label>Min attachment size (MB): <input type="number" name="min_attachment_size_mb" value="{{ user.min_attachment_size_mb }}"></label>
  <label>Older than: <input name="older_than" value="{{ user.older_than }}"></label>
  <label>Min total size (MB): <input type="number" name="min_total_size_mb" value="{{ user.min_total_size_mb }}"></label>
  <label>Batch size: <input type="number" name="batch_size" value="{{ user.batch_size }}"></label>
  <label><input type="checkbox" name="webhook_async" {% if user.webhook_async %}checked{% endif %}> Async webhook (faster, no link in message)</label>
  <button type="submit">Save</button>
</form>
```

**Verify**: Visit `https://gleaner.aldof.duckdns.org` → register → connect Gmail → create API key → configure settings.

#### Task 1.10: Update Main.py with Multi-User Support
**File**: `/mnt/HDD1/dev/06-apps-script-google/Gleaner/app/main.py`
**Major changes**:
1. Add `init_db()` on startup
2. Include auth, gmail, routes routers
3. Replace global config with per-user config from DB
4. Storage path per-user: `STORAGE_ROOT / user_id / download_id`
5. Signed URLs include user_id for verification
6. Email notifications use user's SMTP settings (or global fallback)

**Updated `generate_signed_url`**:
```python
def generate_signed_url(user_id: int, download_id: str) -> str:
    message = f"{user_id}:{download_id}".encode()
    sig = hmac.new(settings.SIGNING_SECRET.encode(), message, hashlib.sha256).hexdigest()[:16]
    return f"{settings.PUBLIC_BASE_URL}/download/{user_id}/{download_id}?sig={sig}"
```

**Updated `verify_signature`**:
```python
def verify_signature(user_id: int, download_id: str, sig: str) -> bool:
    expected = hmac.new(settings.SIGNING_SECRET.encode(), f"{user_id}:{download_id}".encode(), hashlib.sha256).hexdigest()[:16]
    return hmac.compare_digest(expected, sig)
```

**Download endpoint**:
```python
@app.get("/download/{user_id}/{download_id}")
async def download_zip(user_id: int, download_id: str, sig: str = Query(...), db: Session = Depends(get_db)):
    if not verify_signature(user_id, download_id, sig):
        raise HTTPException(403, "Invalid signature")
    record = db.query(AttachmentRecord).filter(AttachmentRecord.download_id == download_id, AttachmentRecord.user_id == user_id).first()
    if not record:
        raise HTTPException(404, "Not found")
    # Serve zip file
```

**Verify**: `cd app && python main.py` → starts, DB initializes, all routes registered.

---

### Phase 2: Modify Apps Script (AttachmentCleaner) — Shared Template for Users

**Overview**: The Apps Script is a **shared template**. Each user:
1. Copies the script to their own Google account (via clasp or manual copy)
2. Runs `setupUserConfig()` once with their personal API key from Gleaner UI
3. Enables the hourly trigger

#### Task 2.1: Update `appsscript.json` — Remove Drive Scopes
**File**: `/mnt/HDD1/dev/06-apps-script-google/99_ARCHIVE/99_ARCHIVE/AttachmentCleaner/appsscript.json`
**Change**: Remove lines 12-14 (`drive.file`, `drive.readonly`, `drive`). Keep `script.external_request` for webhook.

```json
{
  "timeZone": "Europe/Brussels",
  "dependencies": {
    "enabledAdvancedServices": [
      { "userSymbol": "Gmail", "version": "v1", "serviceId": "gmail" }
    ]
  },
  "exceptionLogging": "STACKDRIVER",
  "runtimeVersion": "V8",
  "oauthScopes": [
    "https://www.googleapis.com/auth/gmail.modify",
    "https://www.googleapis.com/auth/script.scriptapp",
    "https://www.googleapis.com/auth/script.external_request"
  ],
  "executionApi": {
    "access": "ANYONE"
  }
}
```

**Verify**: `cat appsscript.json` → scopes list matches.

#### Task 2.2: Update CONFIG in `Code.gs` — Add Webhook Settings (Per-User via PropertiesService)
**File**: `/mnt/HDD1/dev/06-apps-script-google/99_ARCHIVE/99_ARCHIVE/AttachmentCleaner/Code.gs` (lines 27-62)
**Replace** CONFIG block with a hybrid: defaults in code, user-specific values loaded from `PropertiesService` (script properties). This allows each user to set their own webhook URL/secret via a setup function.

```javascript
const CONFIG = {
  /** Minimum attachment size in MB to process (used in Gmail search query). */
  MIN_ATTACHMENT_SIZE_MB: 10,

  /** Only process emails older than this (Gmail search syntax: '1y', '6m', '30d', etc.). */
  OLDER_THAN: '1y',

  /** Minimum TOTAL attachment size per email (MB) to process. Skip emails below this. */
  MIN_TOTAL_SIZE_MB: 10,

  /** Gmail search query. Matches messages with large attachments that haven't been processed yet. */
  get SEARCH_QUERY() {
    return `has:attachment larger:${this.MIN_ATTACHMENT_SIZE_MB}M older_than:${this.OLDER_THAN}`;
  },

  /** Webhook endpoint URL (your FastAPI server) — loaded from script properties, fallback to default. */
  get WEBHOOK_URL() {
    return PropertiesService.getScriptProperties().getProperty('WEBHOOK_URL') || 
           'https://gleaner.aldof.duckdns.org/webhook/gmail-attachments';
  },

  /** Shared secret for webhook authentication (Bearer token) — loaded from script properties. */
  get WEBHOOK_SECRET() {
    return PropertiesService.getScriptProperties().getProperty('WEBHOOK_SECRET') || 
           'your-webhook-secret-here';
  },

  /** Signing secret for download URLs (must match server SIGNING_SECRET) — loaded from script properties. */
  get SIGNING_SECRET() {
    return PropertiesService.getScriptProperties().getProperty('SIGNING_SECRET') || 
           'your-signing-secret-here';
  },

  /** Fire-and-forget: don't wait for webhook response (avoids timeout). Download URL won't be in note. */
  WEBHOOK_ASYNC: true,

  /** Label applied to the rewritten message so it won't be processed again. */
  PROCESSED_LABEL: 'bijlagen-verwerkt',

  /** Maximum number of emails to process per run (prevents Apps Script 6-minute timeout). */
  BATCH_SIZE: 5,

  /** Maximum seconds per execution (Apps Script limit is 360s = 6 min). Leave margin. */
  MAX_RUNTIME_SECONDS: 300,

  /** Whether to compress attachments into a single ZIP per email (saves 30-70% space). */
  ZIP_ATTACHMENTS: true,

  /** Whether to actually execute destructive actions (trash messages). Set to false for dry-run testing. */
  DRY_RUN: false,

  /** Whether to actually move original messages to trash. Override in dry-run mode. */
  TRASH_MESSAGES: true,
};
```

**Add setup function** (after CONFIG, before `// ─── DRIVE INTEGRATION`):

```javascript
/**
 * Setup function: run once per user to configure their webhook credentials.
 * Usage: in Apps Script editor, run setupUserConfig() once.
 */
function setupUserConfig(webhookUrl, webhookSecret, signingSecret) {
  const props = PropertiesService.getScriptProperties();
  if (webhookUrl) props.setProperty('WEBHOOK_URL', webhookUrl);
  if (webhookSecret) props.setProperty('WEBHOOK_SECRET', webhookSecret);
  if (signingSecret) props.setProperty('SIGNING_SECRET', signingSecret);
  Logger.log('User config saved: ' + JSON.stringify({
    WEBHOOK_URL: props.getProperty('WEBHOOK_URL'),
    WEBHOOK_SECRET: props.getProperty('WEBHOOK_SECRET') ? '***' : 'NOT SET',
    SIGNING_SECRET: props.getProperty('SIGNING_SECRET') ? '***' : 'NOT SET'
  }));
}

/**
 * Shows current user config (run to verify).
 */
function showUserConfig() {
  const props = PropertiesService.getScriptProperties();
  Logger.log('WEBHOOK_URL: ' + props.getProperty('WEBHOOK_URL'));
  Logger.log('WEBHOOK_SECRET: ' + (props.getProperty('WEBHOOK_SECRET') ? '***' : 'NOT SET'));
  Logger.log('SIGNING_SECRET: ' + (props.getProperty('SIGNING_SECRET') ? '***' : 'NOT SET'));
}
```

**Verify**: `grep -n "WEBHOOK\|SIGNING\|MIN_TOTAL\|setupUserConfig\|showUserConfig" Code.gs` → shows new config keys and setup functions.

#### Task 2.3: Add `sendToWebhook_()` Function (with .eml backup)
**File**: `/mnt/HDD1/dev/06-apps-script-google/99_ARCHIVE/99_ARCHIVE/AttachmentCleaner/Code.gs`
**Insert** after `getUniqueFilename_()` (around line 120), before `// ─── MESSAGE REWRITING`:

```javascript
// ─── WEBHOOK INTEGRATION ────────────────────────────────────────────────────────

/**
 * Sends attachments to the external webhook server, including .eml backup for rollback.
 * @param {GoogleAppsScript.Gmail.Attachment[]} attachments
 * @param {string} threadId
 * @param {string} messageId
 * @param {GoogleAppsScript.Gmail.GmailMessage} message
 * @returns {{downloadUrl: string, zipSize: number, attachmentCount: number} | null}
 */
function sendToWebhook_(attachments, threadId, messageId, message) {
  // Get raw .eml for rollback backup
  const rawMessage = getRawMessage_(messageId);
  const emlBase64 = Utilities.base64EncodeWebSafe(Utilities.newBlob(getRawMessageBytes_(messageId)).getBytes());

  const payload = {
    threadId: threadId,
    messageId: messageId,
    subject: message.getSubject(),
    from: message.getFrom(),
    date: message.getDate().toISOString(),
    emlBase64: emlBase64,  // For rollback
    attachments: attachments.map(function(att) {
      return {
        filename: att.getName(),
        mimeType: att.getContentType(),
        base64Data: Utilities.base64Encode(att.getBytes())
      };
    })
  };

  const options = {
    method: 'post',
    contentType: 'application/json',
    headers: {
      'Authorization': 'Bearer ' + CONFIG.WEBHOOK_SECRET
    },
    payload: JSON.stringify(payload),
    muteHttpExceptions: true
  };

  if (CONFIG.WEBHOOK_ASYNC) {
    // Fire-and-forget: don't wait for response, avoid timeout
    UrlFetchApp.fetch(CONFIG.WEBHOOK_URL, options);
    Logger.log('[WEBHOOK] Async request sent for message ' + messageId);
    return null; // No downloadUrl available in async mode
  }

  const response = UrlFetchApp.fetch(CONFIG.WEBHOOK_URL, options);
  const responseCode = response.getResponseCode();
  const responseBody = response.getContentText();

  if (responseCode >= 200 && responseCode < 300) {
    const result = JSON.parse(responseBody);
    Logger.log('[WEBHOOK] Success: ' + result.downloadUrl);
    return result;
  } else {
    throw new Error('Webhook failed (HTTP ' + responseCode + '): ' + responseBody);
  }
}
```

**Verify**: `grep -n "sendToWebhook_" Code.gs` → function exists.

#### Task 2.4: Update `buildAttachmentNote_()` to Use Download URL
**File**: `/mnt/HDD1/dev/06-apps-script-google/99_ARCHIVE/99_ARCHIVE/AttachmentCleaner/Code.gs` (lines 355-361)
**Replace** function:

```javascript
/**
 * Builds a human-readable note listing removed attachments with download link.
 * @param {string[]} attachmentNames
 * @param {string} [downloadUrl] - Optional signed download URL from webhook
 * @returns {string} HTML + plain text note
 */
function buildAttachmentNote_(attachmentNames, downloadUrl) {
  const lines = ['De bijlage(s) zijn verwijderd uit deze e-mail en gearchiveerd:'];
  attachmentNames.forEach(function(name) {
    lines.push('  • ' + name);
  });
  if (downloadUrl) {
    lines.push('');
    lines.push('Download alle bijlagen (link verloopt niet):');
    lines.push(downloadUrl);
  } else {
    lines.push('');
    lines.push('De download-link wordt zo snel mogelijk per e-mail gestuurd.');
  }
  return lines.join('\n');
}
```

**Verify**: `grep -A 15 "function buildAttachmentNote_" Code.gs` → shows downloadUrl param.

#### Task 2.5: Update `processAttachments()` to Call Webhook
**File**: `/mnt/HDD1/dev/06-apps-script-google/99_ARCHIVE/99_ARCHIVE/AttachmentCleaner/Code.gs`
**Changes** in `processAttachments()` (around lines 560-620):

1. **Remove** Drive folder creation (lines 567-568):
```javascript
// REMOVE these lines:
// const subfolderName = msgDate + ' - ' + safeSubject;
// const emailFolder = folder.createFolder(subfolderName);
```

2. **Replace** attachment saving loop (lines 577-599) with webhook call:
```javascript
// 1. Send to webhook (get download URL if sync mode)
let downloadUrl = null;
if (!CONFIG.DRY_RUN) {
  const webhookResult = sendToWebhook_(attachments, threadId, messageId, message);
  if (webhookResult && webhookResult.downloadUrl) {
    downloadUrl = webhookResult.downloadUrl;
  }
} else {
  Logger.log('[DRY-RUN] Would send to webhook: ' + attachments.length + ' attachments');
}
```

3. **Update** `buildAttachmentNote_` call (line 602):
```javascript
const attachmentNames = attachments.map(a => a.getName());
const cleanRaw = stripAttachmentsFromRaw_(rawMessage, attachmentNames, downloadUrl);
```

4. **Update** `stripAttachmentsFromRaw_` signature to pass `downloadUrl`:
```javascript
// Change function signature at line 274:
function stripAttachmentsFromRaw_(rawMessage, attachmentNames, downloadUrl) {
  // ... existing code ...
  const attachmentNote = buildAttachmentNote_(attachmentNames, downloadUrl);
  // ... rest unchanged ...
}
```

**Verify**: Run `clasp push` → no syntax errors. `clasp run previewAttachments` → logs show webhook calls.

#### Task 2.6: Remove Unused Drive Functions
**File**: `/mnt/HDD1/dev/06-apps-script-google/99_ARCHIVE/99_ARCHIVE/AttachmentCleaner/Code.gs`
**Delete** functions no longer needed:
- `getOrCreateBackupFolder_()` (lines 74-95)
- `getUniqueFilename_()` (lines 107-120) — keep if used elsewhere, else remove
- `getExtension_()` (lines 128-132) — keep for `sanitize_filename` parity
- `saveAttachment_()` (lines 143-169)

**Verify**: `clasp push` → no references to deleted functions.

---

### Phase 3: Testing (TDD)

#### Task 3.1: Create Test Email with Attachments
**Manual step** (user performs):
1. Compose new email in Gmail to yourself
2. Subject: "TEST: Attachment Cleaner Webhook"
3. Attach 2-3 files (PDF, image, ~5-15 MB total)
4. Send
5. Wait for hourly trigger OR run manually: `clasp run dryRun`

#### Task 3.2: Run Dry-Run & Verify Webhook Receives
**Commands**:
```bash
# In Apps Script project dir
cd /mnt/HDD1/dev/06-apps-script-google
clasp run dryRun
clasp logs --follow
```

**Expected logs**:
```
[WEBHOOK] Async request sent for message <msg-id>
[REBUILD] Stripping attachment: "file.pdf"
[REBUILD] Inserted rewritten message into thread <thread-id>
[TRASH] Original message trashed: <msg-id>
```

**Server logs** (docker-compose or k8s):
```
[WEBHOOK] Received: <msg-id> - TEST: Attachment Cleaner Webhook (3 attachments)
[EMAIL] Sent to your@email.com: https://gleaner.aldof.duckdns.org/download/...?sig=...
```

#### Task 3.3: Verify Rewritten Gmail Message
**Check in Gmail**:
- Original email moved to Trash
- New email in same thread with:
  - Same subject, sender, date
  - Body contains note: "De bijlage(s) zijn verwijderd..." + download link (if sync) or "download-link wordt per e-mail gestuurd" (if async)
  - No attachments
  - Label "bijlagen-verwerkt" applied

#### Task 3.4: Test Download Link
**Click** the download link in the rewritten email OR in notification email → ZIP downloads with correct filename.

#### Task 3.5: Test Rollback (from webhook server)
```bash
# Rollback now uses .eml stored on webhook server
clasp run testRollbackOne
# Verify .eml restored to thread from webhook backup
```

---

### Phase 4: Deploy to Production & User Onboarding

#### Task 4.1: Build & Push Docker Image
```bash
cd /mnt/HDD1/dev/06-apps-script-google/Gleaner
docker build -t your-registry/Gleanerhook:v1.0.0 ./app
docker push your-registry/Gleanerhook:v1.0.0
```

#### Task 4.2: Create Kubernetes Secrets
```bash
# Generate secrets
WEBHOOK_SECRET=$(openssl rand -base64 48)
SIGNING_SECRET=$(openssl rand -base64 48)
JWT_SECRET=$(openssl rand -base64 48)

kubectl create secret generic Gleanerhook-secrets \
  --from-literal=webhook-secret="$WEBHOOK_SECRET" \
  --from-literal=signing-secret="$SIGNING_SECRET" \
  --from-literal=smtp-password='<your-smtp-password>' \
  --from-literal=jwt-secret="$JWT_SECRET" \
  --from-literal=google-client-id='<your-google-oauth-client-id>' \
  --from-literal=google-client-secret='<your-google-oauth-client-secret>' \
  -n your-namespace
```

#### Task 4.3: Deploy Helm Chart
```bash
helm upgrade --install Gleanerhook ./helm/attachment-webhook \
  -n your-namespace \
  --set image.repository=your-registry/Gleanerhook \
  --set image.tag=v1.0.0 \
  --set env.PUBLIC_BASE_URL=https://gleaner.aldof.duckdns.org \
  --set env.SMTP_HOST=your-smtp-host \
  --set env.SMTP_USER=your-smtp-user \
  --set env.SMTP_FROM=noreply@aldof.duckdns.org \
  --set persistence.storageClass=longhorn
```

#### Task 4.4: Admin Setup (One-Time)
1. Visit `https://gleaner.aldof.duckdns.org`
2. Register first admin user (email/password)
3. Connect Gmail via Settings → "Connect Gmail" (OAuth)
4. Configure global SMTP in Helm values or per-user in Settings
5. Verify dashboard works

#### Task 4.5: User Onboarding Guide (For New Users)

**For users who want to use the shared Gleaner instance:**

**Step 1: Get Access**
- Admin creates user account or user self-registers at `https://gleaner.aldof.duckdns.org/auth/register`

**Step 2: Connect Gmail**
1. Log in to Gleaner
2. Go to Settings page
3. Click "Connect Gmail" → authorize Gleaner to access your Gmail
4. Verify your Gmail address shows as connected

**Step 3: Create API Key for Apps Script**
1. In Settings → "API Keys" section
2. Click "Create Key" → name it (e.g., "personal-script")
3. **Copy the full key immediately** (shown only once): `glnr_abc123...`
4. Save it securely — this is your `WEBHOOK_SECRET`

**Step 4: Copy Apps Script Template**
**Option A: Via clasp (recommended)**
```bash
# Clone the shared template
git clone https://github.com/your-org/gmail-attachment-cleaner-template.git
cd gmail-attachment-cleaner-template
clasp login
clasp create --type standalone --title "Gleaner Attachment Cleaner"
clasp push
```

**Option B: Manual copy in Apps Script UI**
1. Open `https://script.google.com`
2. New Project → copy-paste `Code.gs`, `TestCore.gs`, `Rollback.gs` from template
3. Copy `appsscript.json` → Project Settings → "Show manifest" → paste
4. Save

**Step 5: Configure Apps Script with Your Credentials**
In Apps Script editor, run once:
```javascript
// Replace with YOUR values from Gleaner UI
setupUserConfig(
  'https://gleaner.aldof.duckdns.org/webhook/gmail-attachments',
  'glnr_abc123...',  // YOUR API key from Step 3
  '<signing-secret-from-admin>'  // Ask admin for SIGNING_SECRET
);

// Verify
showUserConfig();
```

**Step 6: Test & Enable**
```javascript
// Test with dry-run (safe)
dryRun();
// Check logs: View → Execution logs

// If successful, enable hourly trigger
setupTrigger();
// Or run manually first:
runCleanerWithContinuation();
```

**Step 7: Verify in Gleaner Dashboard**
- Visit `https://gleaner.aldof.duckdns.org` → Dashboard shows your processed emails
- Click "Download" to test ZIP download

---

**For admins setting up a NEW Gleaner instance (self-hosted):**

1. **Prerequisites**: k3s cluster, Longhorn storage, Traefik ingress, cert-manager, Docker registry
2. **Google OAuth**: Create OAuth 2.0 Client ID in Google Cloud Console
   - Authorized redirect URI: `https://gleaner.yourdomain.com/auth/gmail/callback`
   - Save Client ID + Secret
3. **SMTP**: Configure transactional email (SendGrid, Mailgun, Postmark, or own SMTP)
4. **Deploy**: Follow Tasks 4.1-4.3 above
5. **Distribute**: Share the Apps Script template repo + this onboarding guide with users

---

## Tests / Validation

| Test | Command | Expected |
|------|---------|----------|
| Server health | `curl https://gleaner.aldof.duckdns.org/health` | `{"status":"ok"}` |
| User registration | `curl -X POST /auth/register -d "email=test@x.com&password=secret"` | 302 redirect to `/` |
| User login | `curl -X POST /auth/login -d "email=test@x.com&password=secret"` | Cookie `access_token` set |
| Gmail OAuth connect | Visit `/auth/gmail/connect` → authorize | Redirect to `/settings?gmail=connected` |
| API key creation | `curl -H "Cookie: access_token=..." -X POST /auth/me/apikeys` | Returns `glnr_xxx` key |
| Webhook auth fails without token | `curl -X POST /webhook/...` | 401 |
| Webhook auth fails with wrong key | `curl -H "Authorization: Bearer wrong" ...` | 403 |
| Webhook accepts valid API key | `curl -H "Authorization: Bearer glnr_xxx" -d @payload.json ...` | 200 + `{downloadUrl}` |
| Download URL works | `curl "https://gleaner.aldof.duckdns.org/download/1/id?sig=valid"` | ZIP file |
| Download URL rejects invalid sig | `curl "...?sig=invalid"` | 403 |
| Per-user isolation | User A creates key → User B cannot access User A's downloads | 404/403 |
| Apps Script dry-run | `clasp run dryRun` | Logs show webhook call, no trash |
| Apps Script real run | `clasp run cleanOneReal` | Message rewritten, link works |
| Dashboard loads | `curl https://gleaner.aldof.duckdns.org/` | HTML with table |
| API returns user's downloads | `curl -H "Cookie: ..." https://gleaner.aldof.duckdns.org/api/downloads` | `[{id, downloadUrl, ...}]` |
| User config setup | `clasp run setupUserConfig 'url' 'key' 'signing'` | Properties saved |
| Rollback from webhook | `clasp run testRollbackOne` | .eml restored from webhook backup |
| Admin user management | Admin can list/disable users via `/admin/users` | UI works |

---

## Risks, Tradeoffs, Open Questions

**Risks**:
1. **30 MB payload limit** — base64 adds 33%. Emails with >22 MB attachments will fail. Mitigation: `MIN_ATTACHMENT_SIZE_MB` / `MIN_TOTAL_SIZE_MB` config, or chunked upload (future).
2. **Fire-and-forget (async) loses downloadUrl in message** — user only gets link via email. Tradeoff: set `WEBHOOK_ASYNC: false` for sync (slower, but link in message).
3. **Signed URLs never expire** — if `SIGNING_SECRET` leaks, all links compromised. Rotate secret → invalidates all old links. Acceptable for internal use.
4. **Gmail API quota** — `insertRewrittenMessage_` uses Gmail API write quota. Batch size 3-5 keeps daily usage low.
5. **No retry on webhook failure** — current code throws error, continues to next message. Could add retry logic + dead-letter queue.
6. **Multi-user Apps Script** — each user needs their own script project (copied from template). Script properties are per-user.
7. **Google OAuth token refresh** — if refresh token revoked, user must reconnect Gmail. Handle gracefully in UI.

**Resolved Questions**:
1. **SMTP service** — provide host, port, user, pass, TLS, from address for production deploy.
2. **Domain for ingress** → `gleaner.aldof.duckdns.org` (configured in Helm values).
3. **Storage class** → `longhorn` (confirmed).
4. **Retention policy** → `RETENTION_DAYS: 0` (never delete, configurable).
5. **Rollback** → `.eml` backups stored on webhook server (option b implemented via `emlBase64` in webhook payload).
6. **Multi-user architecture** → Single shared Gleaner server, per-user API keys, Apps Script template copied per user.

**Remaining Open Questions**:
1. **SMTP credentials** — still needed for production email notifications.
2. **Webhook secret generation** — use `openssl rand -base64 48` for 64-char secrets.
3. **Apps Script template distribution** — host on GitHub for easy `clasp clone` / manual copy.
4. **Google OAuth Client ID/Secret** — need to create in Google Cloud Console for each Gleaner deployment.
5. **Backup/DR for SQLite/PostgreSQL** — plan for database backups in production.

---

## Files to Commit (Summary)

**New** (webhook server — **Gleaner**):
- `Gleaner/app/models.py` — SQLAlchemy models (User, APIKey, AttachmentRecord)
- `Gleaner/app/database.py` — DB setup, session management
- `Gleaner/app/auth.py` — JWT, password hashing, API key verification
- `Gleaner/app/routes_auth.py` — Register, login, logout, API key management
- `Gleaner/app/gmail_oauth.py` — Gmail OAuth2 flow
- `Gleaner/app/routes_gmail.py` — Gmail OAuth routes
- `Gleaner/app/templates/base.html` — Base template
- `Gleaner/app/templates/login.html` — Login form
- `Gleaner/app/templates/register.html` — Registration form
- `Gleaner/app/templates/settings.html` — User settings (Gmail, API keys, config)
- `Gleaner/app/templates/dashboard.html` — Updated per-user dashboard
- `Gleaner/app/templates/admin/users.html` — Admin user management
- `Gleaner/app/requirements.txt` — Updated with SQLAlchemy, JWT, OAuth libs
- `Gleaner/app/Dockerfile`
- `Gleaner/docker-compose.yml` — With DATABASE_URL
- `Gleaner/helm/attachment-webhook/*` (8 files: Chart.yaml, values.yaml, templates/deployment.yaml, service.yaml, pvc.yaml, ingress.yaml, _helpers.tpl, secret.yaml)

**Modified** (Apps Script — AttachmentCleaner template):
- `99_ARCHIVE/AttachmentCleaner/appsscript.json` (removed Drive scopes)
- `99_ARCHIVE/AttachmentCleaner/Code.gs` (CONFIG with PropertiesService, setupUserConfig/showUserConfig, sendToWebhook_ with emlBase64, buildAttachmentNote_ with downloadUrl, processAttachments webhook integration, stripAttachmentsFromRaw_ signature)
- `99_ARCHIVE/AttachmentCleaner/Rollback.gs` (fetch .eml from webhook `/api/eml/{downloadId}` instead of Drive)

**Deleted from Code.gs**:
- `getOrCreateBackupFolder_`
- `saveAttachment_`
- (keep `getUniqueFilename_`, `getExtension_` if unused)

---

## Execution Offer

Plan saved to `.hermes/plans/2026-11-02_183000-attachment-cleaner-webhook.md`.

Ready to execute via subagent-driven development:
1. **Phase 1** (Gleaner server) — independent, can run in parallel
   - Models, DB, Auth, Gmail OAuth, Multi-user API
   - Templates: base, login, register, settings, dashboard, admin
   - Docker, Helm chart with `gleaner.aldof.duckdns.org`
   - Rollback endpoint `/api/eml/{id}`
2. **Phase 2** (Apps Script template) — depends on server URL/secrets
   - Shared template with PropertiesService config
   - Webhook integration with .eml backup
   - Rollback.gs updated for webhook
3. **Phase 3** (test) — manual verification steps
4. **Phase 4** (deploy & onboard) — requires k8s access, SMTP credentials, Google OAuth Client ID

Want me to start with Phase 1 (complete Gleaner server: models, auth, OAuth, templates, Docker, Helm)?