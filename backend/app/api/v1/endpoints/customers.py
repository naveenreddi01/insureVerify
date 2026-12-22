from __future__ import annotations

import uuid

from fastapi import APIRouter, Depends, Query, status
from sqlalchemy.orm import Session

from app.core.security import Permission, require
from app.database.session import get_db
from app.models import User
from app.schemas.common import Page
from app.schemas.customer import ConsentCreate, ConsentOut, CustomerCreate, CustomerDetail, CustomerListItem, CustomerUpdate
from app.services.customers import CustomerService

router = APIRouter(prefix="/customers", tags=["customers"])


@router.get("", response_model=Page[CustomerListItem])
def list_customers(q: str | None = Query(default=None, max_length=100), page: int = Query(default=1, ge=1),
                   page_size: int = Query(default=20, ge=1, le=100), db: Session = Depends(get_db),
                   _: User = Depends(require(Permission.CUSTOMER_READ))):
    items, total = CustomerService(db).search(q, page, page_size)
    return Page(items=items, total=total, page=page, page_size=page_size)


@router.post("", response_model=CustomerDetail, status_code=status.HTTP_201_CREATED)
def create_customer(data: CustomerCreate, db: Session = Depends(get_db), user: User = Depends(require(Permission.CUSTOMER_WRITE))):
    svc = CustomerService(db)
    return svc.to_detail(svc.get_or_404(svc.create(data, user).id))


@router.get("/{customer_id}", response_model=CustomerDetail)
def get_customer(customer_id: uuid.UUID, db: Session = Depends(get_db), _: User = Depends(require(Permission.CUSTOMER_READ))):
    svc = CustomerService(db)
    return svc.to_detail(svc.get_or_404(customer_id))


@router.patch("/{customer_id}", response_model=CustomerDetail)
def update_customer(customer_id: uuid.UUID, data: CustomerUpdate, db: Session = Depends(get_db),
                    user: User = Depends(require(Permission.CUSTOMER_WRITE))):
    svc = CustomerService(db)
    svc.update(svc.get_or_404(customer_id), data, user)
    return svc.to_detail(svc.get_or_404(customer_id))


@router.post("/{customer_id}/consents", response_model=ConsentOut, status_code=status.HTTP_201_CREATED)
def grant_consent(customer_id: uuid.UUID, data: ConsentCreate, db: Session = Depends(get_db),
                  user: User = Depends(require(Permission.CUSTOMER_WRITE))):
    svc = CustomerService(db)
    return svc.grant_consent(svc.get_or_404(customer_id), data, user)


@router.post("/{customer_id}/consents/{consent_id}/withdraw", response_model=ConsentOut)
def withdraw_consent(customer_id: uuid.UUID, consent_id: uuid.UUID, db: Session = Depends(get_db),
                     user: User = Depends(require(Permission.CUSTOMER_WRITE))):
    """Withdrawing biometric consent immediately erases face images and customer photographs."""
    svc = CustomerService(db)
    return svc.withdraw_consent(svc.get_or_404(customer_id), consent_id, user)
