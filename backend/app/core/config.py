import logging
import secrets
from functools import lru_cache
from typing import Literal

from pydantic import Field, field_validator, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=("../.env", ".env"), extra="ignore")

    app_name: str = "Saturna API"
    database_url: str = "sqlite:///./saturna.db"
    environment: Literal["development", "test", "production"] = "development"
    jwt_secret: str = Field(default="", validation_alias="JWT_SECRET")
    access_minutes: int = Field(default=30, ge=1, validation_alias="JWT_ACCESS_MINUTES")
    refresh_days: int = Field(default=7, ge=1, validation_alias="JWT_REFRESH_DAYS")
    qr_token_ttl_hours: int = Field(default=24, ge=1, le=168, validation_alias="QR_TOKEN_TTL_HOURS")
    cors_origins: str = "http://localhost:5173,http://localhost:8080,http://127.0.0.1:8080"
    public_base_url: str = "http://localhost:8000"

    # WhatsApp Cloud API (si WHATSAPP_TOKEN está vacío se usa el modo simulado)
    whatsapp_token: str = ""
    whatsapp_phone_id: str = ""
    whatsapp_verify_token: str = "saturna-verify"
    whatsapp_app_secret: str = ""
    whatsapp_template_arrival: str = "aviso_llegada"
    whatsapp_template_lang: str = "es"
    whatsapp_graph_version: str = "v21.0"
    whatsapp_template_pickup_assigned: str = "recojo_repartidor_asignado"
    whatsapp_template_delivery_assigned: str = "entrega_repartidor_asignado"
    whatsapp_template_delivery_completed: str = "entrega_completada"
    whatsapp_template_courier_order: str = "nuevo_pedido_repartidor"
    whatsapp_template_pickup_in_center: str = "paquete_entregado_paqueteria"

    # Capas logísticas aditivas (feature flags — todas desactivables sin afectar el flujo base)
    feature_first_mile_pickup: bool = True
    feature_last_mile_delivery: bool = True
    feature_couriers: bool = True
    feature_partner_directory: bool = True
    feature_logistics_admin: bool = True
    feature_superadmin_panel: bool = True
    feature_intake_qr: bool = True
    feature_partner_ops_panel: bool = True
    feature_courier_portal: bool = True
    feature_qr_events: bool = True
    # Correcciones conversacionales (sesión aislada, máquina de estados y formulario de repartidor)
    session_isolation_enabled: bool = True
    state_machine_enabled: bool = True
    courier_form_enabled: bool = True
    session_ttl_hours: float = 24.0
    session_max_messages: int = 50
    state_pause_hours: float = 2.0
    courier_form_url: str = "https://saturna-app.onrender.com/#/postular-repartidor"
    # Portal web del repartidor (ver pedidos, generar el QR de ingreso y escanear el QR del cliente).
    # Vacío = se deduce de COURIER_FORM_URL cambiando la ruta por #/courier
    courier_portal_url: str = ""
    # Imagen del QR de cobro de la plataforma (banco) que el repartidor muestra si le pagan con QR
    payment_qr_url: str = ""
    # Si la deuda de comisión del repartidor supera este monto, no se le asignan pedidos hasta que pague
    courier_debt_limit_bs: float = 100.0
    superadmin_jwt_secret: str = Field(default="", validation_alias="SUPERADMIN_JWT_SECRET")
    # Referencia interna de tipo de cambio (Bs/USD); nunca se muestra al usuario final
    internal_usd_bob_rate: float = 12.10

    # Modelo económico (ajustable sin tocar código; ver docs/VIABILIDAD_ECONOMICA.md)
    commission_pickup_bs: float = Field(default=3.0, ge=0)
    commission_delivery_bs: float = Field(default=3.0, ge=0)
    # Cupo mensual de mensajes IA de vendedores y repartidores, pagado por la plataforma (0 = sin tope)
    platform_ai_monthly_limit: int = Field(default=5000, ge=0)
    # Supuestos de costo para el cálculo de viabilidad (verificar con tarifas vigentes)
    cost_whatsapp_template_usd: float = 0.012
    cost_llm_message_usd: float = 0.0005
    cost_fixed_monthly_bs: float = 300.0
    whatsapp_templates_per_pickup: float = 3.0
    whatsapp_templates_per_package: float = 1.0
    ai_messages_per_order: float = 8.0

    # Modelo de lenguaje (vacío = agente offline por reglas; soporta Gemini y Anthropic)
    llm_api_key: str = ""
    gemini_api_key: str = ""
    llm_model: str = "gemini-flash-lite-latest"

    @property
    def active_llm_api_key(self) -> str:
        return (self.llm_api_key or self.gemini_api_key).strip()

    default_country_code: str = "591"  # Bolivia

    @field_validator("database_url", mode="before")
    @classmethod
    def normalize_database_url(cls, value: str) -> str:
        """Convierte URLs postgresql:// o postgres:// (p. ej. Neon/Render) al driver psycopg v3."""
        if isinstance(value, str):
            raw = value.strip()
            if raw.startswith("postgres://"):
                return "postgresql+psycopg://" + raw.removeprefix("postgres://")
            if raw.startswith("postgresql://"):
                return "postgresql+psycopg://" + raw.removeprefix("postgresql://")
            return raw
        return value

    @model_validator(mode="after")
    def validate_security(self) -> "Settings":
        example_values = {
            "cambia-esto-en-produccion",
            "cambia-esto-por-una-cadena-larga-y-aleatoria",
            "CAMBIAR_POR_UN_SECRETO_ALEATORIO_DE_32_CARACTERES",
        }
        if self.environment == "production":
            if not self.jwt_secret or self.jwt_secret in example_values:
                raise RuntimeError("JWT_SECRET debe configurarse en producción")
            if len(self.jwt_secret) < 32:
                raise RuntimeError("JWT_SECRET debe tener al menos 32 caracteres en producción")
        elif not self.jwt_secret or self.jwt_secret in example_values:
            if self.environment == "test":
                self.jwt_secret = "saturna-test-secret-32-bytes-minimo"
            else:
                self.jwt_secret = secrets.token_urlsafe(48)
                logging.getLogger("saturna.config").warning(
                    "JWT_SECRET no configurado; se generó una clave efímera. Las sesiones se perderán al reiniciar."
                )
        elif len(self.jwt_secret) < 32:
            if self.environment == "test":
                self.jwt_secret = "saturna-test-secret-32-bytes-minimo"
            else:
                raise RuntimeError("JWT_SECRET debe tener al menos 32 caracteres")
        return self

    @property
    def cors_list(self) -> list[str]:
        return [o.strip() for o in self.cors_origins.split(",") if o.strip()]


@lru_cache
def get_settings() -> Settings:
    return Settings()
