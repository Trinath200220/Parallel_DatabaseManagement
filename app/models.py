import uuid
from datetime import datetime
from sqlalchemy import Column, Integer, BigInteger, String, Boolean, DateTime, Text, ForeignKey
from sqlalchemy.orm import declarative_base

Base = declarative_base()

class Account(Base):
    __tablename__ = "accounts"

    id = Column(BigInteger, primary_key=True, index=True)
    name = Column(String(255), nullable=True)
    created_at = Column(DateTime, default=datetime.utcnow, nullable=False)
    updated_at = Column(DateTime, default=datetime.utcnow, onupdate=datetime.utcnow, nullable=False)

    def to_dict(self):
        return {
            "id": self.id,
            "name": self.name,
            "created_at": self.created_at.isoformat() if self.created_at else None,
            "updated_at": self.updated_at.isoformat() if self.updated_at else None,
        }


class User(Base):
    __tablename__ = "users"

    id = Column(BigInteger, primary_key=True, index=True)
    first_name = Column(String(255), nullable=True, default="")
    last_name = Column(String(255), nullable=True, default="")
    email = Column(String(255), unique=True, nullable=False, index=True)
    role = Column(String(50), nullable=False, default="user")
    encrypted_password = Column(String(255), nullable=False)
    account_id = Column(BigInteger, nullable=False, default=1)
    reset_password_token = Column(String(255), nullable=True)
    reset_password_sent_at = Column(DateTime, nullable=True)
    remember_created_at = Column(DateTime, nullable=True)
    sign_in_count = Column(Integer, nullable=False, default=0)
    current_sign_in_at = Column(DateTime, nullable=True)
    last_sign_in_at = Column(DateTime, nullable=True)
    current_sign_in_ip = Column(String(255), nullable=True)
    last_sign_in_ip = Column(String(255), nullable=True)
    failed_attempts = Column(Integer, nullable=False, default=0)
    unlock_token = Column(String(255), nullable=True)
    locked_at = Column(DateTime, nullable=True)
    archived_at = Column(DateTime, nullable=True)
    created_at = Column(DateTime, default=datetime.utcnow, nullable=False)
    updated_at = Column(DateTime, default=datetime.utcnow, onupdate=datetime.utcnow, nullable=False)
    uuid = Column(String(255), nullable=False, default=lambda: str(uuid.uuid4()))
    otp_secret = Column(String(255), nullable=True)
    consumed_timestep = Column(Integer, nullable=True)
    otp_required_for_login = Column(Boolean, nullable=False, default=False)

    def to_dict(self):
        return {
            "id": self.id,
            "first_name": self.first_name,
            "last_name": self.last_name,
            "full_name": f"{self.first_name or ''} {self.last_name or ''}".strip() or self.email.split('@')[0],
            "email": self.email,
            "role": self.role,
            "account_id": self.account_id,
            "sign_in_count": self.sign_in_count,
            "current_sign_in_at": self.current_sign_in_at.isoformat() if self.current_sign_in_at else None,
            "last_sign_in_at": self.last_sign_in_at.isoformat() if self.last_sign_in_at else None,
            "current_sign_in_ip": self.current_sign_in_ip or "N/A",
            "uuid": self.uuid,
            "created_at": self.created_at.isoformat() if self.created_at else None,
            "updated_at": self.updated_at.isoformat() if self.updated_at else None,
        }


class LoginLog(Base):
    __tablename__ = "login_logs"

    id = Column(BigInteger, primary_key=True, index=True)
    user_email = Column(String(255), nullable=True)
    action = Column(String(100), nullable=False)
    source_node = Column(String(50), nullable=False)
    status = Column(String(50), nullable=False)
    ip_address = Column(String(100), nullable=True)
    details = Column(Text, nullable=True)
    created_at = Column(DateTime, default=datetime.utcnow, nullable=False)

    def to_dict(self):
        return {
            "id": self.id,
            "user_email": self.user_email,
            "action": self.action,
            "source_node": self.source_node,
            "status": self.status,
            "ip_address": self.ip_address,
            "details": self.details,
            "created_at": self.created_at.strftime("%Y-%m-%d %H:%M:%S") if self.created_at else None,
        }


class StoredFile(Base):
    __tablename__ = "stored_files"

    id = Column(BigInteger, primary_key=True, index=True)
    filename = Column(String(255), nullable=False, index=True)
    original_name = Column(String(255), nullable=False)
    file_type = Column(String(100), nullable=False)
    file_category = Column(String(50), nullable=False, default="file")
    file_size = Column(BigInteger, nullable=False, default=0)
    storage_location = Column(String(500), nullable=False)
    absolute_path = Column(String(500), nullable=False)
    data_base64 = Column(Text, nullable=True)
    uploaded_by = Column(String(255), nullable=True)
    created_at = Column(DateTime, default=datetime.utcnow, nullable=False)
    updated_at = Column(DateTime, default=datetime.utcnow, onupdate=datetime.utcnow, nullable=False)

    def to_dict(self):
        size_bytes = self.file_size or 0
        if size_bytes < 1024:
            size_str = f"{size_bytes} B"
        elif size_bytes < 1024 * 1024:
            size_str = f"{round(size_bytes / 1024, 1)} KB"
        else:
            size_str = f"{round(size_bytes / (1024 * 1024), 2)} MB"

        return {
            "id": self.id,
            "filename": self.filename,
            "original_name": self.original_name,
            "file_type": self.file_type,
            "file_category": self.file_category,
            "file_size": size_bytes,
            "file_size_human": size_str,
            "storage_location": self.storage_location,
            "absolute_path": self.absolute_path,
            "uploaded_by": self.uploaded_by,
            "created_at": self.created_at.strftime("%Y-%m-%d %H:%M:%S") if self.created_at else None,
            "updated_at": self.updated_at.strftime("%Y-%m-%d %H:%M:%S") if self.updated_at else None,
        }

