"""
Pharma onboarding & admin verification routes.

POST /api/pharma/apply          — Pharma company submits application (public)
GET  /api/pharma/applications   — Admin lists pending applications
POST /api/pharma/verify/{id}    — Admin approves/rejects a pharma company
GET  /api/pharma/{id}           — Public profile of a verified pharma company
GET  /api/pharma/               — List all verified pharma companies

Admin role enforcement: token must have realm role "admin".
"""
import uuid
import logging
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, Request, status
from pydantic import BaseModel, EmailStr, Field
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from database import get_db
from models.pharma import PharmaCompany
from routes.auth import get_current_patient
from utils.http import not_found_error
from middleware.rate_limit import limiter, READ_LIMIT, WRITE_LIMIT

logger = logging.getLogger(__name__)
router = APIRouter(prefix="/api/pharma", tags=["pharma"])


# ── Auth helpers ──────────────────────────────────────────────────────────────

def _require_admin(claims: dict = Depends(get_current_patient)) -> dict:
    roles: list[str] = claims.get("realm_access", {}).get("roles", [])
    if "admin" not in roles:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="admin role required")
    return claims


# ── Schemas ───────────────────────────────────────────────────────────────────

class PharmaApplyRequest(BaseModel):
    name: str
    description: str
    contact_email: EmailStr
    website: Optional[str] = None
    logo_url: Optional[str] = None
    registration_number: Optional[str] = None   # national pharma reg. number
    country: Optional[str] = None


class PharmaVerifyRequest(BaseModel):
    approved: bool
    rejection_reason: Optional[str] = None


class PharmaBindRequest(BaseModel):
    keycloak_id: str = Field(min_length=1, max_length=128)


# ── Routes ────────────────────────────────────────────────────────────────────

@router.post("/apply", status_code=status.HTTP_201_CREATED)
@limiter.limit(WRITE_LIMIT)
async def apply(body: PharmaApplyRequest, request: Request, db: AsyncSession = Depends(get_db)):
    """Any pharma company can submit an application. Starts unverified."""
    company = PharmaCompany(
        id=str(uuid.uuid4()),
        name=body.name,
        country=body.country or "unknown",
        description=body.description,
        contact_email=body.contact_email,
        verified=False,
    )
    db.add(company)
    await db.commit()
    await db.refresh(company)
    logger.info("Pharma application submitted: %s (%s)", company.name, company.id)
    return {"id": company.id, "status": "pending_review"}


@router.get("/applications")
@limiter.limit(READ_LIMIT)
async def list_applications(
    request: Request,
    _: dict = Depends(_require_admin),
    db: AsyncSession = Depends(get_db),
):
    """Admin: list all pharma companies awaiting verification."""
    stmt = select(PharmaCompany).where(PharmaCompany.verified == False).order_by(PharmaCompany.created_at)  # noqa: E712
    companies = (await db.execute(stmt)).scalars().all()
    return [_serialize(c) for c in companies]


@router.post("/verify/{company_id}")
@limiter.limit(WRITE_LIMIT)
async def verify(
    request: Request,
    company_id: str,
    body: PharmaVerifyRequest,
    _: dict = Depends(_require_admin),
    db: AsyncSession = Depends(get_db),
):
    """Admin: approve or reject a pharma company application."""
    company = await db.get(PharmaCompany, company_id)
    if not company:
        raise not_found_error(request, "Company not found")

    company.verified = body.approved
    if not body.approved:
        company.keycloak_id = None
    await db.commit()

    action = "approved" if body.approved else "rejected"
    logger.info("Pharma company %s %s by admin", company_id, action)
    return {"id": company_id, "verified": body.approved, "status": action}


@router.post("/bind/{company_id}")
@limiter.limit(WRITE_LIMIT)
async def bind_identity(
    request: Request,
    company_id: str,
    body: PharmaBindRequest,
    _: dict = Depends(_require_admin),
    db: AsyncSession = Depends(get_db),
):
    company = await db.get(PharmaCompany, company_id)
    if company is None or not company.verified:
        raise not_found_error(request, "Verified company not found")
    if company.keycloak_id is not None:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="Company already bound")
    existing = await db.scalar(
        select(PharmaCompany.id).where(PharmaCompany.keycloak_id == body.keycloak_id)
    )
    if existing is not None:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="Identity already bound")
    company.keycloak_id = body.keycloak_id
    await db.commit()
    return {"id": company.id, "bound": True}


@router.delete("/bind/{company_id}")
@limiter.limit(WRITE_LIMIT)
async def unbind_identity(
    request: Request,
    company_id: str,
    _: dict = Depends(_require_admin),
    db: AsyncSession = Depends(get_db),
):
    company = await db.get(PharmaCompany, company_id)
    if company is None:
        raise not_found_error(request, "Company not found")
    company.keycloak_id = None
    await db.commit()
    return {"id": company.id, "bound": False}


@router.get("/")
@limiter.limit(READ_LIMIT)
async def list_verified(request: Request, db: AsyncSession = Depends(get_db)):
    """Public: list all verified pharma companies."""
    stmt = select(PharmaCompany).where(PharmaCompany.verified == True).order_by(PharmaCompany.name)  # noqa: E712
    companies = (await db.execute(stmt)).scalars().all()
    return [_serialize(c) for c in companies]


@router.get("/{company_id}")
@limiter.limit(READ_LIMIT)
async def get_company(request: Request, company_id: str, db: AsyncSession = Depends(get_db)):
    """Public: get a single verified pharma company profile."""
    company = await db.get(PharmaCompany, company_id)
    if not company or not company.verified:
        raise not_found_error(request, "Company not found")
    return _serialize(company)


def _serialize(c: PharmaCompany) -> dict:
    return {
        "id": c.id,
        "name": c.name,
        "country": c.country,
        "description": c.description,
        "contact_email": c.contact_email,
        "verified": c.verified,
        "stripe_account_id": c.stripe_account_id,
        "created_at": c.created_at.isoformat() if c.created_at else None,
    }
