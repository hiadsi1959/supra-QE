# -*- coding: utf-8 -*-
"""
Déplacement des sorties QE vers un autre disque.

Les .in gardent ``outdir = <dépôt>/outputs/<mat>/`` : après le transfert,
``<dépôt>/outputs`` devient un lien symbolique vers le nouveau dossier.
"""
from __future__ import annotations

import os
import re
import shutil
import subprocess
import threading
import time
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Tuple

_SKIP_FS = frozenset({
    'proc', 'sysfs', 'devtmpfs', 'tmpfs', 'overlay', 'squashfs', 'cgroup',
    'cgroup2', 'securityfs', 'debugfs', 'tracefs', 'fusectl', 'pstore',
    'bpf', 'nsfs', 'autofs', 'ramfs', 'devpts', 'mqueue', 'hugetlbfs',
    'configfs', 'efivarfs', 'binfmt_misc', 'rpc_pipefs', 'fuse.gvfsd-fuse',
    'fuse.portal',
})
_SKIP_MOUNT_PREFIXES = (
    '/proc', '/sys', '/dev', '/run', '/snap', '/boot', '/var/lib/docker',
)
_FORBIDDEN_PREFIXES = (
    '/etc', '/usr', '/bin', '/sbin', '/lib', '/lib64', '/boot', '/proc',
    '/sys', '/dev', '/run', '/snap', '/var/log', '/var/lib', '/root',
)
_MARGIN_BYTES = 2 * 1024 ** 3  # 2 Go de marge après copie

_job_lock = threading.Lock()
_JOB: Dict[str, Any] = {
    'status': 'idle',
    'message': '',
    'src': None,
    'dest': None,
    'bytes_total': 0,
    'bytes_copied': 0,
    'started': None,
    'finished': None,
    'error': None,
    'symlink': None,
}


def job_snapshot() -> Dict[str, Any]:
    with _job_lock:
        return dict(_JOB)


def reset_job() -> None:
    with _job_lock:
        _JOB.update({
            'status': 'idle', 'message': '', 'src': None, 'dest': None,
            'bytes_total': 0, 'bytes_copied': 0, 'started': None,
            'finished': None, 'error': None, 'symlink': None,
        })


def _set_job(**kwargs: Any) -> None:
    with _job_lock:
        _JOB.update(kwargs)


def dir_size_bytes(path: Path) -> int:
    """Taille d'un arbre (sans suivre les liens)."""
    if not path.exists():
        return 0
    try:
        proc = subprocess.run(
            ['du', '-sb', '--apparent-size', str(path)],
            capture_output=True, text=True, timeout=180, check=False,
        )
        if proc.returncode == 0 and proc.stdout.strip():
            return int(proc.stdout.split()[0])
    except (OSError, ValueError, subprocess.TimeoutExpired):
        pass
    total = 0
    for root, _dirs, files in os.walk(path, followlinks=False):
        for name in files:
            try:
                total += (Path(root) / name).stat().st_size
            except OSError:
                continue
    return total


def on_same_device(src: Path, dest: Path) -> bool:
    """Vrai si src et dest (ou son parent) sont sur le même système de fichiers."""
    try:
        src_dev = src.resolve().stat().st_dev
        probe = dest if dest.exists() else dest.parent
        return src_dev == probe.resolve().stat().st_dev
    except OSError:
        return False


def _is_under_prefix(path: Path, prefix: str) -> bool:
    try:
        path.resolve().relative_to(Path(prefix).resolve())
        return True
    except (ValueError, OSError):
        p = str(path)
        return p == prefix or p.startswith(prefix.rstrip('/') + '/')


def dest_blocked_reason(dest: Path, src: Path, repo_root: Path) -> Optional[str]:
    """Raison d'interdiction, ou None si le chemin est acceptable."""
    try:
        dest_abs = dest.expanduser()
        if not dest_abs.is_absolute():
            return 'Le chemin cible doit être absolu (ex. /mnt/data/supra-outputs).'
        dest_res = dest_abs.resolve() if dest_abs.exists() else dest_abs
    except (OSError, RuntimeError):
        return 'Chemin cible illisible.'
    src_res = src.resolve()
    if dest_res == src_res:
        return 'La cible est déjà le dossier des sorties.'
    try:
        dest_res.relative_to(src_res)
        return 'La cible est à l’intérieur des sorties actuelles.'
    except ValueError:
        pass
    for bad in _FORBIDDEN_PREFIXES:
        if _is_under_prefix(dest_res, bad):
            return f'Chemin système interdit ({bad}).'
    # Ne pas écraser le dépôt (sources, venv, config).
    try:
        dest_res.relative_to(repo_root.resolve())
        return 'Ne déplace pas les sorties à l’intérieur du dépôt supra-QE.'
    except ValueError:
        pass
    return None


def list_mounts(outputs_dir: Path) -> List[Dict[str, Any]]:
    """Points de montage utilisables (espace libre, hors FS virtuels)."""
    seen = set()
    rows: List[Dict[str, Any]] = []
    try:
        text = Path('/proc/mounts').read_text(encoding='utf-8', errors='replace')
    except OSError:
        text = ''
    try:
        out_dev = outputs_dir.resolve().stat().st_dev if outputs_dir.exists() else None
    except OSError:
        out_dev = None
    for line in text.splitlines():
        parts = line.split()
        if len(parts) < 3:
            continue
        _dev, raw_mp, fstype = parts[0], parts[1], parts[2]
        mp = raw_mp.replace('\\040', ' ')
        if fstype in _SKIP_FS:
            continue
        if any(mp == p or mp.startswith(p + '/') for p in _SKIP_MOUNT_PREFIXES):
            continue
        if mp in seen:
            continue
        seen.add(mp)
        mount = Path(mp)
        if not mount.is_dir():
            continue
        try:
            usage = shutil.disk_usage(mount)
            st_dev = mount.stat().st_dev
        except OSError:
            continue
        writable = os.access(mount, os.W_OK | os.X_OK)
        rows.append({
            'mount': mp,
            'fstype': fstype,
            'free_gb': round(usage.free / (1024 ** 3), 2),
            'total_gb': round(usage.total / (1024 ** 3), 2),
            'writable': writable,
            'is_current': out_dev is not None and st_dev == out_dev,
            'suggested': str(mount / 'supra-outputs'),
        })
    rows.sort(key=lambda r: (r['is_current'], -r['free_gb']))
    return rows


def update_config_outputs_dir(repo_root: Path, dest: Path) -> None:
    """Écrit ou met à jour SUPRA_OUTPUTS_DIR dans config.env (autres clés intactes)."""
    cfg = repo_root / 'config.env'
    line = f'export SUPRA_OUTPUTS_DIR="{dest}"'
    if not cfg.exists():
        cfg.write_text(
            '# Mis à jour par l’API (déplacement des sorties)\n' + line + '\n',
            encoding='utf-8',
        )
        try:
            os.chmod(cfg, 0o600)
        except OSError:
            pass
        return
    text = cfg.read_text(encoding='utf-8')
    if re.search(r'^export SUPRA_OUTPUTS_DIR=', text, re.M):
        text = re.sub(r'^export SUPRA_OUTPUTS_DIR=.*$', line, text, count=1, flags=re.M)
    else:
        text = text.rstrip() + '\n' + line + '\n'
    cfg.write_text(text, encoding='utf-8')


def copy_tree_progress(
    src: Path,
    dest: Path,
    progress: Optional[Callable[[int], None]] = None,
) -> int:
    """Copie src → dest (fichiers réguliers). Retourne les octets copiés."""
    dest.mkdir(parents=True, exist_ok=True)
    copied = 0
    for root, dirs, files in os.walk(src, followlinks=False):
        rel = Path(root).relative_to(src)
        target_dir = dest / rel
        target_dir.mkdir(parents=True, exist_ok=True)
        for name in files:
            sfile = Path(root) / name
            dfile = target_dir / name
            try:
                shutil.copy2(sfile, dfile, follow_symlinks=False)
                copied += sfile.stat().st_size
            except OSError:
                shutil.copy2(sfile, dfile)
                try:
                    copied += sfile.stat().st_size
                except OSError:
                    pass
            if progress:
                progress(copied)
        dirs[:] = [d for d in dirs if d not in ('.', '..')]
    return copied


def install_outputs_symlink(repo_root: Path, dest: Path) -> Path:
    """
    ``<repo>/outputs`` → dest. L’ancien dossier est renommé puis effacé
    pour libérer le disque d’origine. Retourne le chemin du lien.
    """
    link = repo_root / 'outputs'
    dest = dest.resolve()
    dest.mkdir(parents=True, exist_ok=True)
    backup: Optional[Path] = None
    if link.exists() or link.is_symlink():
        backup = repo_root / f'outputs.bak.{int(time.time())}'
        link.rename(backup)
    os.symlink(str(dest), str(link), target_is_directory=True)
    if backup is not None:
        if backup.is_symlink() or backup.is_file():
            backup.unlink()
        elif backup.is_dir():
            shutil.rmtree(backup, ignore_errors=False)
    return link


def validate_relocate(
    src: Path,
    dest: Path,
    repo_root: Path,
    *,
    allow_same_disk: bool = False,
) -> Tuple[Optional[str], Dict[str, Any]]:
    """(erreur, infos). infos contient size_bytes, dest_free, same_disk."""
    info: Dict[str, Any] = {
        'size_bytes': 0,
        'dest_free': None,
        'same_disk': False,
    }
    blocked = dest_blocked_reason(dest, src, repo_root)
    if blocked:
        return blocked, info
    if not src.is_dir():
        return 'Dossier des sorties introuvable.', info
    parent = dest.parent if not dest.exists() else dest
    if not parent.exists():
        return f'Le dossier parent n’existe pas : {parent}', info
    if not os.access(parent, os.W_OK | os.X_OK):
        return f'Pas le droit d’écrire dans {parent}.', info
    if dest.exists() and not dest.is_dir():
        return 'La cible existe déjà et n’est pas un dossier.', info
    same = on_same_device(src, dest)
    info['same_disk'] = same
    if same and not allow_same_disk:
        return (
            'La cible est sur le même disque : ça ne libère pas d’espace. '
            'Branche un disque externe / un autre montage, ou indique son chemin.',
            info,
        )
    size = dir_size_bytes(src)
    info['size_bytes'] = size
    try:
        probe = dest if dest.exists() else dest.parent
        free = shutil.disk_usage(probe).free
        info['dest_free'] = free
    except OSError as exc:
        return f'Impossible de mesurer l’espace cible : {exc}', info
    if free < size + _MARGIN_BYTES:
        need = (size + _MARGIN_BYTES) / (1024 ** 3)
        have = free / (1024 ** 3)
        return (
            f'Pas assez d’espace sur la cible ({have:.1f} Go libres, '
            f'il faut ~{need:.1f} Go).',
            info,
        )
    return None, info


def run_relocate(
    src: Path,
    dest: Path,
    repo_root: Path,
    *,
    allow_same_disk: bool = False,
    on_applied: Optional[Callable[[Path], None]] = None,
) -> None:
    """Copie, lien symbolique, config.env. Met à jour _JOB. À lancer dans un thread."""
    err, info = validate_relocate(
        src, dest, repo_root, allow_same_disk=allow_same_disk,
    )
    if err:
        _set_job(status='error', error=err, message=err, finished=time.time())
        return
    dest.mkdir(parents=True, exist_ok=True)
    _set_job(
        status='running',
        message='Copie des sorties…',
        src=str(src),
        dest=str(dest),
        bytes_total=info['size_bytes'],
        bytes_copied=0,
        started=time.time(),
        finished=None,
        error=None,
    )

    def progress(n: int) -> None:
        _set_job(bytes_copied=n)

    src_resolved = src.resolve()
    dest_resolved = dest.resolve()
    try:
        copy_tree_progress(src, dest, progress)
        _set_job(message='Lien symbolique outputs/ → nouveau disque…')
        link = install_outputs_symlink(repo_root, dest)
        update_config_outputs_dir(repo_root, dest_resolved)
        leftover = src_resolved
        try:
            leftover_res = leftover.resolve() if leftover.exists() else leftover
        except OSError:
            leftover_res = leftover
        if leftover.exists() and leftover_res != dest_resolved:
            try:
                leftover_res.relative_to(dest_resolved)
            except ValueError:
                if leftover.is_symlink() or leftover.is_file():
                    leftover.unlink(missing_ok=True)
                elif leftover.is_dir():
                    shutil.rmtree(leftover, ignore_errors=True)
        if on_applied:
            on_applied(dest_resolved)
        _set_job(
            status='done',
            message='Sorties déplacées. Les .in gardent outdir = outputs/ (lien).',
            symlink=str(link),
            dest=str(dest_resolved),
            bytes_copied=info['size_bytes'],
            finished=time.time(),
            error=None,
        )
    except (OSError, shutil.Error, RuntimeError) as exc:
        _set_job(
            status='error',
            error=str(exc),
            message=f'Échec du déplacement : {exc}',
            finished=time.time(),
        )
