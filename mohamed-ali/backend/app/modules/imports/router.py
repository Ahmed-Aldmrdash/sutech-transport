"""Upload endpoints for the two sheets, plus a ready-to-fill template for each."""
from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import Response
from pydantic import BaseModel, Field
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.session import get_db_session
from app.modules.auth.dependencies import require_roles, require_same_origin
from app.modules.auth.models import Account
from app.modules.imports import drivers, students
from app.modules.imports.sheet import SheetError

router = APIRouter(tags=["imports"])
csrf = Depends(require_same_origin)
registrar = require_roles("registration", "super_admin")
company_only = require_roles("bus_company")
XLSX = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"


class SheetUpload(BaseModel):
    file_name: str = Field(min_length=1, max_length=255)
    content_type: str = Field(default="", max_length=120)
    data_base64: str = Field(min_length=4)
    dry_run: bool = True


def _fail(exc: SheetError):
    raise HTTPException(status_code=422, detail={"code": exc.code, "message": str(exc)})


def _file(data: bytes, name: str) -> Response:
    return Response(content=data, media_type=XLSX, headers={"Content-Disposition": f'attachment; filename="{name}"'})


@router.post("/admin/imports/students", operation_id="imports.students", dependencies=[csrf])
async def post_students_import(body: SheetUpload, session: AsyncSession = Depends(get_db_session),
                               actor: Account = Depends(registrar)):
    try:
        return await students.import_students(session, actor, body.file_name, body.content_type, body.data_base64, body.dry_run)
    except SheetError as exc:
        _fail(exc)


@router.get("/admin/imports/students/template", operation_id="imports.studentsTemplate")
async def get_students_template(_: Account = Depends(registrar)):
    return _file(students.template(), "SUWay-students-template.xlsx")


@router.post("/bus-company/imports/drivers", operation_id="imports.drivers", dependencies=[csrf])
async def post_drivers_import(body: SheetUpload, session: AsyncSession = Depends(get_db_session),
                              actor: Account = Depends(company_only)):
    try:
        return await drivers.import_drivers(session, actor, body.file_name, body.content_type, body.data_base64, body.dry_run)
    except SheetError as exc:
        _fail(exc)


@router.get("/bus-company/imports/drivers/template", operation_id="imports.driversTemplate")
async def get_drivers_template(_: Account = Depends(company_only)):
    return _file(drivers.template(), "SUWay-drivers-template.xlsx")
