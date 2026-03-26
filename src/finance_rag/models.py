"""
SQLAlchemy 2.0 ORM models mapping to the existing SQLite schema.
"""

from __future__ import annotations

from datetime import date, datetime
from typing import List, Optional

from sqlalchemy import (
    Boolean, Date, DateTime, Float, ForeignKey, Integer, String, Text,
    UniqueConstraint, func,
)
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, relationship


class Base(DeclarativeBase):
    pass


class ProcessedFile(Base):
    __tablename__ = "processed_files"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    file_hash: Mapped[str] = mapped_column(Text, nullable=False, unique=True)
    file_path: Mapped[Optional[str]] = mapped_column(Text)
    processed_at: Mapped[Optional[datetime]] = mapped_column(
        DateTime, server_default=func.current_timestamp()
    )


class AccountName(Base):
    __tablename__ = "account_names"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    name: Mapped[str] = mapped_column(Text, nullable=False, unique=True)

    transactions: Mapped[List["Transaction"]] = relationship(back_populates="account_name")
    csv_formats: Mapped[List["CsvFormat"]] = relationship(back_populates="account_name")


class Category(Base):
    __tablename__ = "categories"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    name: Mapped[str] = mapped_column(Text, nullable=False, unique=True)

    transactions: Mapped[List["Transaction"]] = relationship(back_populates="budget_category")
    budgets: Mapped[List["Budget"]] = relationship(back_populates="category")
    receipt_items: Mapped[List["ReceiptItem"]] = relationship(back_populates="budget_category")
    default_for_merchants: Mapped[List["MerchantName"]] = relationship(
        back_populates="default_category", foreign_keys="MerchantName.default_category_id"
    )


class MerchantName(Base):
    __tablename__ = "merchant_names"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    name: Mapped[str] = mapped_column(Text, nullable=False, unique=True)
    amount: Mapped[Optional[str]] = mapped_column(Text)
    days_of_week: Mapped[Optional[str]] = mapped_column(Text)
    days_of_month: Mapped[Optional[str]] = mapped_column(Text)
    months: Mapped[Optional[str]] = mapped_column(Text)
    default_category_id: Mapped[Optional[int]] = mapped_column(
        Integer, ForeignKey("categories.id"), nullable=True
    )

    aliases: Mapped[List["MerchantAlias"]] = relationship(back_populates="merchant")
    transactions: Mapped[List["Transaction"]] = relationship(back_populates="merchant_name")
    default_category: Mapped[Optional["Category"]] = relationship(
        back_populates="default_for_merchants", foreign_keys=[default_category_id]
    )


class MerchantAlias(Base):
    __tablename__ = "merchant_aliases"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    merchant_id: Mapped[int] = mapped_column(Integer, ForeignKey("merchant_names.id"), nullable=False)
    alias: Mapped[str] = mapped_column(Text, nullable=False, unique=True)

    merchant: Mapped["MerchantName"] = relationship(back_populates="aliases")


class Transaction(Base):
    __tablename__ = "transactions"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    content_hash: Mapped[bytes] = mapped_column(nullable=False, unique=True)
    account_name_id: Mapped[int] = mapped_column(Integer, ForeignKey("account_names.id"), nullable=False)
    date: Mapped[Optional[date]] = mapped_column(Date)
    amount: Mapped[Optional[float]] = mapped_column(Float)
    description: Mapped[Optional[str]] = mapped_column(Text)
    merchant_name_id: Mapped[Optional[int]] = mapped_column(
        Integer, ForeignKey("merchant_names.id"), nullable=True
    )
    bank_category: Mapped[Optional[str]] = mapped_column(Text)
    budget_category_id: Mapped[Optional[int]] = mapped_column(
        Integer, ForeignKey("categories.id"), nullable=True
    )
    split: Mapped[int] = mapped_column(Integer, default=0)
    reviewed: Mapped[int] = mapped_column(Integer, default=0)
    created_at: Mapped[Optional[datetime]] = mapped_column(
        DateTime, server_default=func.current_timestamp()
    )
    updated_at: Mapped[Optional[datetime]] = mapped_column(
        DateTime, server_default=func.current_timestamp()
    )

    account_name: Mapped["AccountName"] = relationship(back_populates="transactions")
    merchant_name: Mapped[Optional["MerchantName"]] = relationship(back_populates="transactions")
    budget_category: Mapped[Optional["Category"]] = relationship(back_populates="transactions")
    splits: Mapped[List["TransactionSplit"]] = relationship(back_populates="transaction")
    receipts: Mapped[List["Receipt"]] = relationship(back_populates="transaction")


class TransactionSplit(Base):
    __tablename__ = "transaction_splits"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    transaction_id: Mapped[int] = mapped_column(Integer, ForeignKey("transactions.id"), nullable=False)
    amount: Mapped[float] = mapped_column(Float, nullable=False)
    budget_category: Mapped[Optional[str]] = mapped_column(Text)
    note: Mapped[Optional[str]] = mapped_column(Text)

    transaction: Mapped["Transaction"] = relationship(back_populates="splits")


class CsvFormat(Base):
    __tablename__ = "csv_formats"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    account_name_id: Mapped[int] = mapped_column(Integer, ForeignKey("account_names.id"), nullable=False)
    csv_header: Mapped[str] = mapped_column(Text, nullable=False)
    field_name: Mapped[str] = mapped_column(Text, nullable=False)
    sign: Mapped[int] = mapped_column(Integer, default=1)
    date_format: Mapped[Optional[str]] = mapped_column(Text)

    account_name: Mapped["AccountName"] = relationship(back_populates="csv_formats")


class Receipt(Base):
    __tablename__ = "receipts"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    image_path: Mapped[str] = mapped_column(Text, nullable=False, unique=True)
    processed_at: Mapped[Optional[datetime]] = mapped_column(DateTime)
    business_name: Mapped[Optional[str]] = mapped_column(Text)
    business_address: Mapped[Optional[str]] = mapped_column(Text)
    transaction_date: Mapped[Optional[date]] = mapped_column(Date)
    subtotal: Mapped[Optional[float]] = mapped_column(Float)
    tax: Mapped[Optional[float]] = mapped_column(Float)
    total: Mapped[Optional[float]] = mapped_column(Float)
    transaction_id: Mapped[Optional[int]] = mapped_column(
        Integer, ForeignKey("transactions.id"), nullable=True
    )
    status: Mapped[str] = mapped_column(Text, default="pending")

    transaction: Mapped[Optional["Transaction"]] = relationship(back_populates="receipts")
    items: Mapped[List["ReceiptItem"]] = relationship(back_populates="receipt")


class ReceiptItem(Base):
    __tablename__ = "receipt_items"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    receipt_id: Mapped[int] = mapped_column(Integer, ForeignKey("receipts.id"), nullable=False)
    name: Mapped[Optional[str]] = mapped_column(Text)
    quantity: Mapped[float] = mapped_column(Float, default=1.0)
    unit_price: Mapped[Optional[float]] = mapped_column(Float)
    total_price: Mapped[Optional[float]] = mapped_column(Float)
    tax_amount: Mapped[float] = mapped_column(Float, default=0.0)
    budget_category_id: Mapped[Optional[int]] = mapped_column(
        Integer, ForeignKey("categories.id"), nullable=True
    )

    receipt: Mapped["Receipt"] = relationship(back_populates="items")
    budget_category: Mapped[Optional["Category"]] = relationship(back_populates="receipt_items")


class MonthlyIncome(Base):
    __tablename__ = "monthly_income"
    __table_args__ = (UniqueConstraint("year", "month"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    year: Mapped[int] = mapped_column(Integer, nullable=False)
    month: Mapped[int] = mapped_column(Integer, nullable=False)
    expected: Mapped[float] = mapped_column(Float, nullable=False)


class Budget(Base):
    __tablename__ = "budgets"
    __table_args__ = (UniqueConstraint("year", "month", "category_id"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    year: Mapped[int] = mapped_column(Integer, nullable=False)
    month: Mapped[int] = mapped_column(Integer, nullable=False)
    category_id: Mapped[int] = mapped_column(Integer, ForeignKey("categories.id"), nullable=False)
    amount: Mapped[float] = mapped_column(Float, nullable=False)

    category: Mapped["Category"] = relationship(back_populates="budgets")
