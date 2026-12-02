"""Backup consistente do SQLite e transcrições para um repositório PRIVADO no GitHub."""
import asyncio
import base64
from contextlib import closing
import io
import json
import logging
import os
from pathlib import Path
import sqlite3
import tempfile
import urllib.error
import urllib.parse
import urllib.request
import zipfile
from datetime import datetime, timezone

from database.database import DATABASE

logger = logging.getLogger(__name__)
ROOT = Path(__file__).resolve().parent.parent
PERIOD_SECONDS = 600  # 10 minutos
MAX_FILE_BYTES = 20 * 1024 * 1024


def _http_json(url, token, method="GET", payload=None):
    headers = {
        "Accept": "application/vnd.github+json",
        "Authorization": f"Bearer {token}",
        "X-GitHub-Api-Version": "2022-11-28",
        "User-Agent": "robux-store-backup",
    }
    data = None
    if payload is not None:
        data = json.dumps(payload).encode("utf-8")
        headers["Content-Type"] = "application/json"
    req = urllib.request.Request(url, data=data, headers=headers, method=method)
    with urllib.request.urlopen(req, timeout=45) as resp:
        return json.load(resp)


def restaurar_se_necessario():
    """Recupera o último snapshot antes de iniciar as migrações e os envios."""
    if DATABASE.is_file() and DATABASE.stat().st_size:
        return
    token = os.getenv("GITHUB_BACKUP_TOKEN", "").strip()
    repo = os.getenv("GITHUB_BACKUP_REPO", "").strip()
    branch = os.getenv("GITHUB_BACKUP_BRANCH", "main").strip() or "main"
    if not token or repo.count("/") != 1 or not all(repo.split("/")):
        raise RuntimeError("Banco ausente. Configure GITHUB_BACKUP_TOKEN e GITHUB_BACKUP_REPO "
                           "para restaurar o backup privado, ou coloque database.db ao lado de main.py.")
    base = f"https://api.github.com/repos/{repo}"
    ref = urllib.parse.quote(branch, safe="")
    try:
        arquivo = _http_json(f"{base}/contents/backups/ultimo-backup.zip?ref={ref}", token)
        if arquivo["size"] > MAX_FILE_BYTES:
            raise ValueError("O ZIP excede o limite de backup de 20 MB.")
        if not arquivo.get("content"):
            arquivo = _http_json(f"{base}/git/blobs/{arquivo['sha']}", token)
        dados = base64.b64decode(arquivo["content"])
    except urllib.error.HTTPError as erro:
        raise RuntimeError(f"Falha ao baixar o backup (GitHub HTTP {erro.code}). Confira o token, "
                           "o repositório, a branch e backups/ultimo-backup.zip.") from erro

    with tempfile.TemporaryDirectory(dir=DATABASE.parent) as pasta:
        copia = Path(pasta) / "database.db"
        with zipfile.ZipFile(io.BytesIO(dados)) as pacote:
            copia.write_bytes(pacote.read("database.db"))
            with closing(sqlite3.connect(copia.as_uri() + "?mode=ro", uri=True)) as db:
                tabelas = {r[0] for r in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
                if not {"clientes", "vendas", "configuracoes"} <= tabelas or db.execute("PRAGMA integrity_check").fetchall() != [("ok",)]:
                    raise ValueError("O backup não contém um banco íntegro da loja.")
            for item in pacote.infolist():
                partes = item.filename.split("/")
                if partes[:-1] not in (["transcripts"], ["utils", "transcripts"]):
                    continue
                nome = partes[-1]
                if not nome.endswith(".html") or Path(nome).name != nome or "\\" in nome or ":" in nome:
                    continue
                destino = DATABASE.parent.joinpath(*partes)
                if not destino.exists():
                    destino.parent.mkdir(parents=True, exist_ok=True)
                    temporario = Path(pasta) / "transcript.tmp"
                    temporario.write_bytes(pacote.read(item))
                    temporario.replace(destino)
        copia.replace(DATABASE)
    print("✅ Banco restaurado do backup privado do GitHub.")


def _make_archive():
    """Usa a API de backup do SQLite, segura mesmo com escritas concorrentes."""
    if not DATABASE.is_file():
        raise FileNotFoundError(f"Banco não encontrado: {DATABASE}")
    data = io.BytesIO()
    with tempfile.TemporaryDirectory() as folder:
        snapshot_path = Path(folder) / "database.db"
        with closing(sqlite3.connect(DATABASE.as_uri() + "?mode=ro", uri=True, timeout=30)) as source:
            with closing(sqlite3.connect(str(snapshot_path), timeout=30)) as destination:
                source.backup(destination)
        with zipfile.ZipFile(data, "w", compression=zipfile.ZIP_DEFLATED) as bundle:
            bundle.write(snapshot_path, "database.db")
            bundle.writestr("backup_info.json", json.dumps({
                "created_at_utc": datetime.now(timezone.utc).isoformat(),
                "contents": "Banco SQLite e transcrições HTML, quando disponíveis",
            }, ensure_ascii=False))
            for directory in (ROOT / "transcripts", ROOT / "utils" / "transcripts"):
                if not directory.is_dir():
                    continue
                for file in directory.glob("*.html"):
                    if file.is_file() and file.stat().st_size <= MAX_FILE_BYTES:
                        bundle.write(file, file.relative_to(ROOT).as_posix())
    result = data.getvalue()
    if len(result) > MAX_FILE_BYTES:
        raise ValueError("Backup superior a 20 MB. Usar armazenamento de backup próprio.")
    return result


def _backup_once(token, repository, branch):
    api_base = f"https://api.github.com/repos/{repository}/contents"
    remote_path = "backups/ultimo-backup.zip"
    url = f"{api_base}/{remote_path}?ref={urllib.parse.quote(branch, safe='')}"
    sha = None
    try:
        current = _http_json(url, token)
        sha = current.get("sha")
    except urllib.error.HTTPError as error:
        if error.code != 404:
            raise
    archive = _make_archive()
    payload = {
        "message": f"Backup automático {datetime.now(timezone.utc):%Y-%m-%d %H:%M} UTC",
        "content": base64.b64encode(archive).decode("ascii"),
        "branch": branch,
    }
    if sha:
        payload["sha"] = sha
    upload_url = f"{api_base}/{remote_path}"
    _http_json(upload_url, token, method="PUT", payload=payload)
    logger.info("Backup do SQLite enviado com sucesso ao GitHub.")


async def github_backup_loop(bot):
    token = os.getenv("GITHUB_BACKUP_TOKEN", "").strip()
    repository = os.getenv("GITHUB_BACKUP_REPO", "").strip()
    branch = os.getenv("GITHUB_BACKUP_BRANCH", "main").strip()
    if not token or not repository:
        logger.warning("Backup GitHub desligado: defina GITHUB_BACKUP_TOKEN e GITHUB_BACKUP_REPO.")
        return
    if repository.count("/") != 1 or not all(repository.split("/")):
        logger.error("GITHUB_BACKUP_REPO inválido: esperado usuario/repositorio")
        return
    await bot.wait_until_ready()
    while not bot.is_closed():
        try:
            # Falhar de forma segura: nunca escreve credenciais nem dados em logs.
            await asyncio.to_thread(_backup_once, token, repository, branch)
        except Exception as error:
            logger.error("Falha no backup GitHub: %s: %s", type(error).__name__, error)
        await asyncio.sleep(PERIOD_SECONDS)
