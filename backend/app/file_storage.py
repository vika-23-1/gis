from sqlalchemy import LargeBinary
from sqlalchemy.orm import mapped_column, Mapped
# Document file bytes are persisted in PostgreSQL so backups cover both metadata and originals.
Document.file_content: Mapped[bytes | None] = mapped_column(LargeBinary, nullable=True)
