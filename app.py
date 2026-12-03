import hashlib
import hmac
import logging
import os
import secrets
import threading
import time
import uuid
from pathlib import Path
from typing import Annotated, Literal

from fastapi import Depends, FastAPI, Header, HTTPException, Request, Response
from fastapi.responses import FileResponse, PlainTextResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import Boolean, Float, Integer, String, create_engine, select
from sqlalchemy.orm import DeclarativeBase, Mapped, Session, mapped_column, sessionmaker
from sqlalchemy.pool import StaticPool

logging.basicConfig(level=logging.INFO)
logger = logging.getLogger("smc_dashboard")

WEB_DIR = Path(__file__).parent / "web"
DATABASE_URL = os.getenv("DATABASE_URL", "sqlite:///./smc_dashboard.db")
if DATABASE_URL.startswith("postgres://"):
    DATABASE_URL = DATABASE_URL.replace("postgres://", "postgresql+psycopg://", 1)
elif DATABASE_URL.startswith("postgresql://"):
    DATABASE_URL = DATABASE_URL.replace("postgresql://", "postgresql+psycopg://", 1)

engine_options = {}
if DATABASE_URL.startswith("sqlite"):
    engine_options["connect_args"] = {"check_same_thread": False}
    if DATABASE_URL in {"sqlite://", "sqlite:///:memory:"}:
        engine_options["poolclass"] = StaticPool

engine = create_engine(DATABASE_URL, pool_pre_ping=True, **engine_options)
SessionLocal = sessionmaker(bind=engine, expire_on_commit=False)


class Base(DeclarativeBase):
    pass


class TerminalState(Base):
    __tablename__ = "terminal_state"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, default=1)
    last_seen: Mapped[float] = mapped_column(Float, nullable=False)
    demo: Mapped[bool] = mapped_column(Boolean, nullable=False)
    server_label: Mapped[str] = mapped_column(String(100), nullable=False)
    currency: Mapped[str] = mapped_column(String(10), nullable=False)
    balance: Mapped[float] = mapped_column(Float, nullable=False)
    equity: Mapped[float] = mapped_column(Float, nullable=False)
    free_margin: Mapped[float] = mapped_column(Float, nullable=False)
    started_at: Mapped[float | None] = mapped_column(Float, nullable=True)
    starting_equity: Mapped[float | None] = mapped_column(Float, nullable=True)


class Position(Base):
    __tablename__ = "positions"

    ticket: Mapped[str] = mapped_column(String(80), primary_key=True)
    symbol: Mapped[str] = mapped_column(String(32), nullable=False)
    side: Mapped[str] = mapped_column(String(4), nullable=False)
    volume: Mapped[float] = mapped_column(Float, nullable=False)
    open_price: Mapped[float] = mapped_column(Float, nullable=False)
    current_price: Mapped[float] = mapped_column(Float, nullable=False)
    profit: Mapped[float] = mapped_column(Float, nullable=False)
    stop_loss: Mapped[float] = mapped_column(Float, nullable=False)
    take_profit: Mapped[float] = mapped_column(Float, nullable=False)


class Deal(Base):
    __tablename__ = "deals"

    ticket: Mapped[str] = mapped_column(String(80), primary_key=True)
    timestamp: Mapped[float] = mapped_column(Float, nullable=False)
    symbol: Mapped[str] = mapped_column(String(32), nullable=False)
    side: Mapped[str] = mapped_column(String(4), nullable=False)
    volume: Mapped[float] = mapped_column(Float, nullable=False)
    profit: Mapped[float] = mapped_column(Float, nullable=False)
    commission: Mapped[float] = mapped_column(Float, nullable=False)
    swap: Mapped[float] = mapped_column(Float, nullable=False)


class EquitySnapshot(Base):
    __tablename__ = "equity_snapshots"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    timestamp: Mapped[float] = mapped_column(Float, nullable=False)
    equity: Mapped[float] = mapped_column(Float, nullable=False)


class TradeCommand(Base):
    __tablename__ = "trade_commands"

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    created_at: Mapped[float] = mapped_column(Float, nullable=False)
    updated_at: Mapped[float] = mapped_column(Float, nullable=False)
    symbol: Mapped[str] = mapped_column(String(32), nullable=False)
    side: Mapped[str] = mapped_column(String(4), nullable=False)
    volume: Mapped[float] = mapped_column(Float, nullable=False)
    sl_points: Mapped[int] = mapped_column(Integer, nullable=False)
    tp_points: Mapped[int] = mapped_column(Integer, nullable=False)
    status: Mapped[str] = mapped_column(String(16), nullable=False)
    ticket: Mapped[str] = mapped_column(String(80), nullable=False, default="")
    fill_price: Mapped[float | None] = mapped_column(Float, nullable=True)
    message: Mapped[str] = mapped_column(String(240), nullable=False, default="")


class StrictModel(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)


class LoginInput(StrictModel):
    password: str = Field(min_length=1, max_length=512)


class OrderInput(StrictModel):
    symbol: str = Field(min_length=1, max_length=32, pattern=r"^[A-Za-z0-9._+-]+$")
    side: Literal["BUY", "SELL"]
    volume: float = Field(gt=0, le=0.10)
    sl_points: int = Field(ge=20, le=20000)
    tp_points: int = Field(ge=20, le=20000)


class PositionInput(StrictModel):
    ticket: str = Field(min_length=1, max_length=80)
    symbol: str = Field(min_length=1, max_length=32, pattern=r"^[A-Za-z0-9._+-]+$")
    side: Literal["BUY", "SELL"]
    volume: float = Field(gt=0, le=100000)
    open_price: float
    current_price: float
    profit: float
    stop_loss: float = Field(ge=0)
    take_profit: float = Field(ge=0)


class DealInput(StrictModel):
    ticket: str = Field(min_length=1, max_length=80)
    timestamp: int = Field(ge=0)
    symbol: str = Field(min_length=1, max_length=32, pattern=r"^[A-Za-z0-9._+-]+$")
    side: Literal["BUY", "SELL"]
    volume: float = Field(gt=0, le=100000)
    profit: float
    commission: float
    swap: float


class HeartbeatInput(StrictModel):
    demo: bool
    server: str = Field(min_length=1, max_length=100)
    currency: str = Field(min_length=1, max_length=10)
    balance: float = Field(ge=0)
    equity: float = Field(ge=0)
    free_margin: float
    positions: list[PositionInput] = Field(default_factory=list, max_length=100)
    deals: list[DealInput] = Field(default_factory=list, max_length=100)


class CommandResultInput(StrictModel):
    id: str = Field(min_length=36, max_length=36)
    success: bool
    ticket: str = Field(default="", max_length=80)
    price: float | None = None
    message: str = Field(default="", max_length=240)


class ResolveCommandInput(StrictModel):
    acknowledged: Literal[True]


app = FastAPI(title="SMC MT5 Demo Dashboard", docs_url=None, redoc_url=None)
login_attempts: dict[str, list[float]] = {}
login_attempts_lock = threading.Lock()
LOGIN_WINDOW_SECONDS = 15 * 60
LOGIN_MAX_ATTEMPTS = 5


def _check_login_rate_limit(client_ip: str) -> None:
    now = time.monotonic()
    with login_attempts_lock:
        recent = [
            attempt
            for attempt in login_attempts.get(client_ip, [])
            if now - attempt < LOGIN_WINDOW_SECONDS
        ]
        if len(recent) >= LOGIN_MAX_ATTEMPTS:
            login_attempts[client_ip] = recent
            raise HTTPException(
                status_code=429,
                detail="Trop de tentatives de connexion. Réessaie dans 15 minutes.",
            )
        login_attempts[client_ip] = recent


def _record_failed_login(client_ip: str) -> None:
    now = time.monotonic()
    with login_attempts_lock:
        recent = [
            attempt
            for attempt in login_attempts.get(client_ip, [])
            if now - attempt < LOGIN_WINDOW_SECONDS
        ]
        login_attempts[client_ip] = [*recent, now]


def _setting(name: str) -> str:
    value = os.getenv(name, "")
    if not value:
        raise HTTPException(status_code=503, detail=f"Le paramètre serveur {name} n'est pas configuré.")
    return value


def _make_session_cookie() -> str:
    expiry = int(time.time()) + 8 * 60 * 60
    nonce = secrets.token_urlsafe(16)
    payload = f"{expiry}.{nonce}"
    signature = hmac.new(
        _setting("SESSION_SECRET").encode(), payload.encode(), hashlib.sha256
    ).hexdigest()
    return f"{payload}.{signature}"


def _valid_session(token: str | None) -> bool:
    if not token:
        return False
    try:
        expiry_text, nonce, signature = token.split(".", 2)
        expiry = int(expiry_text)
    except (ValueError, TypeError):
        return False
    if expiry <= time.time():
        return False
    payload = f"{expiry_text}.{nonce}"
    expected = hmac.new(
        _setting("SESSION_SECRET").encode(), payload.encode(), hashlib.sha256
    ).hexdigest()
    return hmac.compare_digest(signature.encode("utf-8"), expected.encode("utf-8"))


def require_dashboard_session(request: Request) -> None:
    if not _valid_session(request.cookies.get("smc_session")):
        raise HTTPException(status_code=401, detail="Session expirée. Connecte-toi à nouveau.")


def require_terminal_token(
    authorization: Annotated[str | None, Header()] = None,
) -> None:
    if not authorization or not authorization.startswith("Bearer "):
        raise HTTPException(status_code=401, detail="Jeton du terminal invalide.")
    provided = authorization.removeprefix("Bearer ").strip()
    if not hmac.compare_digest(
        provided.encode("utf-8"), _setting("TERMINAL_TOKEN").encode("utf-8")
    ):
        raise HTTPException(status_code=401, detail="Jeton du terminal invalide.")


def get_db():
    with SessionLocal() as db:
        yield db


def _allowed_symbols() -> set[str]:
    configured = os.getenv("MT5_ALLOWED_SYMBOLS", "EURUSD")
    return {symbol.strip() for symbol in configured.split(",") if symbol.strip()}


def _is_connected(terminal: TerminalState | None, now: float) -> bool:
    return terminal is not None and now - terminal.last_seen <= 35


@app.on_event("startup")
def validate_configuration() -> None:
    app_password = _setting("APP_PASSWORD")
    session_secret = _setting("SESSION_SECRET")
    _setting("TERMINAL_TOKEN")
    if len(app_password) < 12:
        raise RuntimeError("APP_PASSWORD doit contenir au moins 12 caractères.")
    if len(session_secret) < 32:
        raise RuntimeError("SESSION_SECRET doit contenir au moins 32 caractères.")
    if not _allowed_symbols():
        raise RuntimeError("MT5_ALLOWED_SYMBOLS doit contenir au moins un symbole.")
    Base.metadata.create_all(engine)


@app.get("/health")
def health() -> dict[str, str]:
    return {"status": "ok"}


@app.get("/login")
def login_page() -> FileResponse:
    return FileResponse(WEB_DIR / "login.html")


@app.post("/api/login")
def login(payload: LoginInput, request: Request, response: Response) -> dict[str, str]:
    expected = _setting("APP_PASSWORD")
    client_ip = request.client.host if request.client else "unknown"
    _check_login_rate_limit(client_ip)
    if not hmac.compare_digest(payload.password.encode("utf-8"), expected.encode("utf-8")):
        _record_failed_login(client_ip)
        logger.warning("Rejected dashboard login from %s", client_ip)
        raise HTTPException(status_code=401, detail="Mot de passe incorrect.")
    with login_attempts_lock:
        login_attempts.pop(client_ip, None)
    response.set_cookie(
        "smc_session",
        _make_session_cookie(),
        max_age=8 * 60 * 60,
        httponly=True,
        secure=os.getenv("COOKIE_SECURE", "true").lower() != "false",
        samesite="strict",
        path="/",
    )
    return {"status": "ok"}


@app.post("/api/logout", dependencies=[Depends(require_dashboard_session)])
def logout(response: Response) -> dict[str, str]:
    response.delete_cookie(
        "smc_session",
        httponly=True,
        secure=os.getenv("COOKIE_SECURE", "true").lower() != "false",
        samesite="strict",
        path="/",
    )
    return {"status": "ok"}


@app.get("/api/dashboard", dependencies=[Depends(require_dashboard_session)])
def dashboard(db: Annotated[Session, Depends(get_db)]) -> dict:
    now = time.time()
    terminal = db.get(TerminalState, 1)
    connected = _is_connected(terminal, now)
    demo = bool(terminal and terminal.demo)
    snapshots = db.scalars(
        select(EquitySnapshot).order_by(EquitySnapshot.timestamp.desc()).limit(200)
    ).all()
    snapshots.reverse()
    if terminal and terminal.started_at is not None:
        snapshots = [item for item in snapshots if item.timestamp >= terminal.started_at]
    positions = db.scalars(select(Position).order_by(Position.symbol, Position.ticket)).all()
    deal_query = select(Deal).order_by(Deal.timestamp.desc()).limit(50)
    if terminal and terminal.started_at is not None:
        deal_query = (
            select(Deal)
            .where(Deal.timestamp >= int(terminal.started_at))
            .order_by(Deal.timestamp.desc())
            .limit(50)
        )
    deals = db.scalars(deal_query).all()
    commands = db.scalars(
        select(TradeCommand).order_by(TradeCommand.created_at.desc()).limit(20)
    ).all()

    start_equity = terminal.starting_equity if terminal and demo else None
    equity_change = terminal.equity - start_equity if terminal and start_equity is not None and connected else None
    equity_change_percent = (
        equity_change / start_equity * 100
        if equity_change is not None and start_equity
        else None
    )

    return {
        "terminal": {
            "connected": connected,
            "demo": demo,
            "server": terminal.server_label if terminal and connected else "",
            "currency": terminal.currency if terminal and connected else "",
            "last_seen": terminal.last_seen if terminal and connected else None,
        },
        "account": {
            "balance": terminal.balance if terminal and connected and demo else None,
            "equity": terminal.equity if terminal and connected and demo else None,
            "free_margin": terminal.free_margin if terminal and connected and demo else None,
            "position_count": len(positions) if connected and demo else 0,
        },
        "performance": {
            "pnl": equity_change,
            "pnl_percent": equity_change_percent,
            "started_at": terminal.started_at if terminal and demo else None,
            "equity": [
                {"timestamp": item.timestamp, "value": item.equity}
                for item in snapshots
            ] if connected and demo else [],
        },
        "positions": [
            {
                "ticket": item.ticket,
                "symbol": item.symbol,
                "side": item.side,
                "volume": item.volume,
                "open_price": item.open_price,
                "current_price": item.current_price,
                "profit": item.profit,
                "stop_loss": item.stop_loss,
                "take_profit": item.take_profit,
            }
            for item in positions
        ] if connected and demo else [],
        "deals": [
            {
                "ticket": item.ticket,
                "timestamp": item.timestamp,
                "symbol": item.symbol,
                "side": item.side,
                "volume": item.volume,
                "net_profit": item.profit + item.commission + item.swap,
            }
            for item in deals
        ] if connected and demo else [],
        "commands": [
            {
                "id": item.id,
                "created_at": item.created_at,
                "symbol": item.symbol,
                "side": item.side,
                "volume": item.volume,
                "status": item.status,
                "ticket": item.ticket,
                "fill_price": item.fill_price,
                "message": item.message,
            }
            for item in commands
        ],
        "allowed_symbols": sorted(_allowed_symbols()),
    }


@app.post("/api/orders", status_code=202, dependencies=[Depends(require_dashboard_session)])
def create_order(payload: OrderInput, db: Annotated[Session, Depends(get_db)]) -> dict[str, str]:
    if payload.symbol not in _allowed_symbols():
        raise HTTPException(status_code=422, detail="Ce symbole n'est pas autorisé dans la configuration MT5.")
    if abs(payload.volume * 100 - round(payload.volume * 100)) > 1e-8:
        raise HTTPException(status_code=422, detail="Le volume doit avancer par pas de 0,01 lot.")

    now = time.time()
    terminal = db.scalar(
        select(TerminalState).where(TerminalState.id == 1).with_for_update()
    )
    if not _is_connected(terminal, now):
        raise HTTPException(status_code=409, detail="Le terminal MT5 est hors ligne.")
    if not terminal.demo:
        raise HTTPException(status_code=403, detail="Les ordres sont réservés au compte MT5 de démonstration.")

    active_command = db.scalar(
        select(TradeCommand).where(TradeCommand.status.in_(("queued", "sent")))
    )
    if active_command:
        raise HTTPException(status_code=409, detail="Un ordre précédent attend encore une confirmation MT5.")

    command = TradeCommand(
        id=str(uuid.uuid4()),
        created_at=now,
        updated_at=now,
        symbol=payload.symbol,
        side=payload.side,
        volume=payload.volume,
        sl_points=payload.sl_points,
        tp_points=payload.tp_points,
        status="queued",
        ticket="",
        message="En attente du terminal MT5 de démonstration.",
    )
    db.add(command)
    db.commit()
    return {"id": command.id, "status": command.status}


@app.post("/api/terminal/heartbeat", dependencies=[Depends(require_terminal_token)])
def terminal_heartbeat(
    payload: HeartbeatInput, db: Annotated[Session, Depends(get_db)]
) -> dict[str, str]:
    now = time.time()
    terminal = db.get(TerminalState, 1)
    if not payload.demo:
        if terminal is None:
            terminal = TerminalState(
                id=1,
                last_seen=now,
                demo=False,
                server_label="",
                currency="",
                balance=0,
                equity=0,
                free_margin=0,
                started_at=None,
                starting_equity=None,
            )
            db.add(terminal)
        else:
            terminal.last_seen = now
            terminal.demo = False
            terminal.server_label = ""
            terminal.currency = ""
            terminal.balance = 0
            terminal.equity = 0
            terminal.free_margin = 0
            terminal.started_at = None
            terminal.starting_equity = None
        db.query(Position).delete()
        db.commit()
        logger.error("Blocked non-demo MT5 terminal heartbeat; no account data stored.")
        raise HTTPException(status_code=403, detail="Ce pont accepte uniquement un compte MT5 de démonstration.")

    if terminal is None:
        terminal = TerminalState(
            id=1,
            last_seen=now,
            demo=payload.demo,
            server_label=payload.server,
            currency=payload.currency,
            balance=payload.balance,
            equity=payload.equity,
            free_margin=payload.free_margin,
            started_at=now if payload.demo else None,
            starting_equity=payload.equity if payload.demo else None,
        )
        db.add(terminal)
    else:
        if payload.demo and not terminal.demo:
            terminal.started_at = now
            terminal.starting_equity = payload.equity
        terminal.last_seen = now
        terminal.demo = payload.demo
        terminal.server_label = payload.server
        terminal.currency = payload.currency
        terminal.balance = payload.balance
        terminal.equity = payload.equity
        terminal.free_margin = payload.free_margin
        if not payload.demo:
            terminal.started_at = None
            terminal.starting_equity = None

    db.query(Position).delete()
    for item in payload.positions:
        db.add(Position(**item.model_dump()))
    for item in payload.deals:
        db.merge(Deal(**item.model_dump()))
    latest_snapshot = db.scalar(
        select(EquitySnapshot).order_by(EquitySnapshot.timestamp.desc()).limit(1)
    )
    if (
        latest_snapshot is None
        or latest_snapshot.timestamp < terminal.started_at
        or now - latest_snapshot.timestamp >= 60
    ):
        db.add(EquitySnapshot(timestamp=now, equity=payload.equity))
    db.commit()
    return {"status": "ok"}


@app.get(
    "/api/terminal/poll",
    response_class=PlainTextResponse,
    dependencies=[Depends(require_terminal_token)],
)
def poll_terminal_commands(db: Annotated[Session, Depends(get_db)]) -> str:
    now = time.time()
    terminal = db.get(TerminalState, 1)
    if not _is_connected(terminal, now) or not terminal.demo:
        return "NO_COMMAND"
    expired_commands = db.scalars(
        select(TradeCommand).where(
            TradeCommand.status == "queued",
            TradeCommand.created_at < now - 60,
        )
    ).all()
    for expired in expired_commands:
        expired.status = "expired"
        expired.updated_at = now
        expired.message = "Ordre expiré sans être remis au terminal."
    if expired_commands:
        db.commit()
    command = db.scalar(
        select(TradeCommand)
        .where(TradeCommand.status == "queued")
        .order_by(TradeCommand.created_at)
        .with_for_update()
        .limit(1)
    )
    if command is None:
        return "NO_COMMAND"

    command.status = "sent"
    command.updated_at = now
    command.message = "Transmis au terminal ; en attente du résultat."
    db.commit()
    return (
        f"{command.id}|{command.side}|{command.symbol}|{command.volume:.2f}"
        f"|{command.sl_points}|{command.tp_points}"
    )


@app.post("/api/terminal/result", dependencies=[Depends(require_terminal_token)])
def terminal_result(
    payload: CommandResultInput, db: Annotated[Session, Depends(get_db)]
) -> dict[str, str]:
    command = db.get(TradeCommand, payload.id)
    if command is None:
        raise HTTPException(status_code=404, detail="Ordre inconnu.")
    if command.status in {"filled", "failed"}:
        same_result = (command.status == "filled") == payload.success
        if same_result:
            return {"status": command.status}
        raise HTTPException(status_code=409, detail="Cet ordre a déjà reçu un résultat différent.")
    if command.status not in {"sent", "unconfirmed"}:
        raise HTTPException(status_code=409, detail="Cet ordre n'a pas été transmis au terminal.")

    command.status = "filled" if payload.success else "failed"
    command.ticket = payload.ticket
    command.fill_price = payload.price
    command.message = payload.message or ("Ordre exécuté sur le compte démo." if payload.success else "Ordre refusé par MT5.")
    command.updated_at = time.time()
    db.commit()
    return {"status": command.status}


@app.post(
    "/api/orders/{order_id}/resolve",
    dependencies=[Depends(require_dashboard_session)],
)
def resolve_unconfirmed_order(
    order_id: str,
    payload: ResolveCommandInput,
    db: Annotated[Session, Depends(get_db)],
) -> dict[str, str]:
    command = db.get(TradeCommand, order_id)
    if command is None:
        raise HTTPException(status_code=404, detail="Ordre inconnu.")
    if command.status != "sent":
        raise HTTPException(status_code=409, detail="Seul un ordre sans confirmation peut être vérifié.")
    if time.time() - command.created_at < 60:
        raise HTTPException(status_code=409, detail="Attends une minute avant de résoudre un ordre sans réponse.")

    command.status = "unconfirmed"
    command.updated_at = time.time()
    command.message = "Vérifié manuellement dans MT5 par l'utilisateur ; aucun nouvel envoi effectué."
    db.commit()
    return {"status": command.status}


app.mount("/", StaticFiles(directory=WEB_DIR, html=True), name="web")
