"""Access layer (spike) — raw resource-access capability. Policy-free by design.

This is the durable core: deterministic scripts import it directly; the MCP
adapter wraps it for the agent. See ../../GROUND_TRUTH.md and ../../design/.
"""

from .common import Result, OpHandle
from .windows import WinHost
from .centos import CentosHost
from .session import win, centos

__all__ = ["WinHost", "CentosHost", "Result", "OpHandle", "win", "centos"]
