"""Fail-closed allowlist and filesystem policy for registered tools."""

import fnmatch
import os
from pathlib import Path

from assistant.config import Config, PROJECT_ROOT


class PolicyError(ValueError):
    """An action is outside the permitted local scope."""


def known_folder(name: str) -> Path:
    """Resolve the Windows user folder, including redirected known folders."""
    if os.name == "nt":
        import winreg

        names = {
            "Documents": "Personal",
            "Downloads": "{374DE290-123F-4565-9164-39C4925E467B}",
            "Desktop": "Desktop",
            "Pictures": "My Pictures",
        }
        try:
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, r"Software\Microsoft\Windows\CurrentVersion\Explorer\User Shell Folders") as key:
                value, _ = winreg.QueryValueEx(key, names[name])
            return Path(os.path.expandvars(value))
        except OSError:
            pass
    return Path.home() / name


class Policy:
    def __init__(self, config: Config, *, roots: list[Path] | None = None):
        self.folders = {n.casefold(): known_folder(n) for n in config.paths.known_folders} if roots is None else {}
        self.roots = tuple(p.resolve() for p in (roots if roots is not None else [PROJECT_ROOT, *self.folders.values()]))
        self.apps = {name.casefold().strip(): value for name, value in config.apps.items()}
        for name, candidates in config.app_candidates.items():
            key = name.casefold().strip()
            if key in self.apps:
                continue
            for candidate in candidates:
                path = Path(os.path.expandvars(candidate))
                if path.is_absolute() and path.suffix.casefold() == ".exe" and path.is_file():
                    self.apps[key] = str(path)
                    break
        self.app_aliases = {alias.casefold().strip(): target.casefold().strip() for alias, target in config.app_aliases.items() if target.casefold().strip() in self.apps}
        self.denied_components = {p.casefold() for p in config.security.denied_path_components}
        self.denied_patterns = tuple(p.casefold() for p in config.security.denied_file_patterns)

    def resolve_app(self, name: str) -> str:
        """Resolve an exact configured friendly name; never accept an executable from the model."""
        try:
            return self.apps[self.canonical_app_name(name)]
        except KeyError:
            raise PolicyError("App is not allowlisted.") from None

    def canonical_app_name(self, name: str) -> str:
        key = name.casefold().strip()
        return self.app_aliases.get(key, key)

    def _check_components(self, path: Path) -> None:
        for part in path.parts:
            normalized = part.rstrip(" .").casefold()
            if normalized in self.denied_components or any(fnmatch.fnmatchcase(normalized, pattern) for pattern in self.denied_patterns):
                raise PolicyError("Path is denied by security policy.")

    def resolve_path(self, value: str | Path, *, default_folder: str | None = None,
                     reject_reparse: bool = False) -> Path:
        """Reject traversal, remote paths, alternate streams and resolved escapes."""
        raw = str(value)
        alias = raw.casefold().strip()
        if alias in self.folders:
            raw = str(self.folders[alias])
        else:
            # Support Desktop/Projects and other known-folder-relative paths.
            first, separator, rest = raw.replace("\\", "/").partition("/")
            if separator and first.casefold() in self.folders:
                raw = str(self.folders[first.casefold()] / rest)
        if not raw or raw.startswith(("\\\\", "//")):
            raise PolicyError("Remote or device paths are not permitted.")
        path = Path(raw)
        if ".." in path.parts or any(":" in part for part in path.parts if part != path.anchor):
            raise PolicyError("Traversal or alternate data streams are not permitted.")
        if not path.is_absolute():
            if path.drive or path.root:
                raise PolicyError("Drive-relative paths are not permitted.")
            path = self.folders.get(default_folder, PROJECT_ROOT) / path
        self._check_components(path)
        if reject_reparse:
            import stat
            for component in (path, *path.parents):
                try:
                    attributes = getattr(component.lstat(), "st_file_attributes", 0)
                    if component.is_symlink() or attributes & stat.FILE_ATTRIBUTE_REPARSE_POINT:
                        raise PolicyError(f"Link or junction requires explicit handling: {component}")
                except FileNotFoundError:
                    continue
        try:
            resolved = path.resolve()
        except (OSError, RuntimeError, ValueError):
            raise PolicyError("Path could not be resolved.") from None
        self._check_components(resolved)
        if not any(resolved.is_relative_to(root) for root in self.roots):
            raise PolicyError("Path is outside allowed folders.")
        return resolved
