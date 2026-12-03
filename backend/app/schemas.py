from datetime import datetime
from pydantic import BaseModel, EmailStr, ConfigDict, Field

class Token(BaseModel):
    access_token: str
    token_type: str = "bearer"
class LoginRequest(BaseModel):
    email: EmailStr
    password: str
class RegisterRequest(BaseModel):
    email: EmailStr
    full_name: str = Field(min_length=2, max_length=255)
    password: str = Field(min_length=10, max_length=128)
class UserOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: int
    email: str
    full_name: str
    role: str
    is_active: bool
    created_at: datetime
class UserUpdate(BaseModel):
    role: str | None = None
    is_active: bool | None = None
class CategoryIn(BaseModel):
    name: str = Field(min_length=1, max_length=255)
    description: str | None = None
class CategoryOut(CategoryIn):
    model_config = ConfigDict(from_attributes=True)
    id: int
class DocumentOut(BaseModel):
    id: int
    title: str
    original_name: str
    file_type: str
    file_size: int
    category_id: int | None
    category_name: str | None
    uploaded_by: str
    created_at: datetime
class LogOut(BaseModel):
    id: int
    action: str
    details: str
    duration_ms: int
    created_at: datetime
