from fastapi import APIRouter

from app.api.v1.endpoints import claims, customers, medical, misc, verification

api_router = APIRouter()
api_router.include_router(misc.router)
api_router.include_router(customers.router)
api_router.include_router(claims.router)
api_router.include_router(verification.router)
api_router.include_router(medical.router)
