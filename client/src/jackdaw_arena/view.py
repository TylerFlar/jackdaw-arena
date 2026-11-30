"""A jackdaw ``Game`` built from an episode's player view, kept across the episode.

An agent that plans with the engine (a search, rollouts, score previews) needs a game to plan
on, and the Arena gives it only the player's view. jackdaw (0.3.2 and later) builds one from
the view: every field a player sees is the view's, the hidden parts are stand-ins, and a
``ViewTracker`` keeps it across the episode with the actions the agent took, so it knows what
those actions taught and no view lists. It's the game ``BalatroGymnasiumEnv.view_game()``
gives locally. The client itself doesn't depend on jackdaw; this needs it installed.
"""

from __future__ import annotations

import inspect
import warnings
from collections.abc import Mapping
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from jackdaw_arena.spec import Spec

JACKDAW = "uv add git+https://github.com/TylerFlar/jackdaw-balatro.git --branch main"


class ViewGame:
    """One episode's game from its views: :meth:`game` before an action, :meth:`stepped`
    after it. Given the Arena's ``spec``, it warns when the installed jackdaw's action space
    isn't the Arena's."""

    def __init__(self, spec: Spec | None = None) -> None:
        try:
            from jackdaw.core import ViewTracker
        except ImportError:
            raise ImportError(
                "view_game() needs jackdaw 0.3.2 or later (Python 3.12+), which builds the "
                f"game from the view: {JACKDAW}"
            ) from None
        if spec is not None:
            _check_action_space(spec)
        self._tracker = ViewTracker()
        self._game: Any = None

    def reset(self) -> None:
        self._tracker.reset()
        self._game = None

    def game(
        self, view: Mapping[str, Any], fill: Mapping[int, Mapping[str, Any]] | None = None
    ) -> Any:
        """The game for ``view``, the episode's view now (a copy, to step as you like).
        ``fill`` builds it again with the face-down cards it names set (jackdaw 0.4.1 and
        later), and the games after keep them."""
        if fill is not None:
            if "fill" not in inspect.signature(self._tracker.update).parameters:
                raise TypeError(
                    "view_game(fill=...) needs jackdaw 0.4.1 or later, which fills in the hidden "
                    f"cards of the game: {JACKDAW}"
                )
            self._game = self._tracker.update(view, fill=fill)
        elif self._game is None:
            self._game = self._tracker.update(view)
        return self._game.clone()

    def before_step(self, view: Mapping[str, Any] | None) -> None:
        """Before a step: the game for the state it leaves, if :meth:`game` didn't build it."""
        if self._game is None and view is not None:
            self._game = self._tracker.update(view)

    def stepped(self, action: int | Mapping[str, Any]) -> None:
        """After a step with ``action`` as the protocol took it: a factored action steps the
        game; an index leaves no action to step it with (the table is the server's), and the
        next game builds on this one as it is."""
        if isinstance(action, Mapping):
            self._tracker.step(action)
        self._game = None


def _release(version: str) -> tuple[int, ...] | None:
    """``"0.4.1"`` as ``(0, 4, 1)``; ``None`` for anything else."""
    parts = version.split(".")
    return tuple(int(p) for p in parts) if all(p.isdigit() for p in parts) else None


def _check_action_space(spec: Spec) -> None:
    """Warn when the installed jackdaw's action space (``ACTION_VERSION``) isn't the Arena's:
    an agent that plans with it may choose actions the Arena doesn't offer, or miss ones it
    does. jackdaw 0.4 (action space 3), for one, has Aura name its card. On the same action
    space, warn when it's an older release than the Arena's, which may not build every view the
    Arena serves (0.4.1's view shows the face-down cards a Tarot turns over)."""
    try:
        from jackdaw import _core
    except ImportError:
        return
    release = spec.engine_version
    installed = getattr(_core, "__version__", "?")
    install = f"uv add git+https://github.com/TylerFlar/jackdaw-balatro.git --tag v{release}"
    ours = getattr(_core, "ACTION_VERSION", None)
    if ours is not None and ours != spec.action_version:
        warnings.warn(
            f"the installed jackdaw ({installed}) has action space {ours}, the Arena's "
            f"(jackdaw {release}) {spec.action_version}: plan with the Arena's release, or the "
            f"actions you choose may not be the ones it offers. {install}",
            stacklevel=4,
        )
        return
    mine, theirs = _release(installed), _release(release)
    if mine is not None and theirs is not None and mine < theirs:
        warnings.warn(
            f"the installed jackdaw ({installed}) is older than the Arena's ({release}), and "
            f"may not build every view it serves into a game. {install}",
            stacklevel=4,
        )
