"""Contrôle du numéro de séquence (`identity.seq`) des rapports, bassin par bassin.

Le contrôleur numérote ses rapports avec un compteur monotone persisté : deux rapports successifs
ont des `seq` consécutifs, même après un redémarrage (qui change seulement `boot_id`). Le fog en
déduit, pour chaque rapport reçu :

- `seq` suivant : cas nominal ;
- `seq` plus loin que le suivant : des rapports manquent, le trou est signalé ; un rapport rejoué
  plus tard qui le comble est accepté ;
- `seq` déjà dépassé, même `boot_id` : soit un doublon (même clé d'idempotence déjà en base,
  ignoré), soit un rejeu suspect (rejeté) ; c'est au dépôt de trancher ;
- `boot_id` inconnu avec un `seq` qui recule : compteur du contrôleur réinitialisé (base locale
  perdue), accepté et signalé ;
- `boot_id` d'un démarrage précédent : rapport tamponné avant le redémarrage et rejoué ensuite,
  accepté (les doublons sont écartés par la clé d'idempotence).

Classe pure, sans base ni réseau. L'état est rechargé de la base au démarrage du fog
(`SequenceTracker.restore`) ; les trous en attente, eux, ne survivent pas au redémarrage.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum
from uuid import UUID

MAX_TRACKED_GAP = 1000
"""Au-delà, un trou est signalé sans mémoriser chaque `seq` manquant (48 h = 576 rapports)."""


class Verdict(Enum):
    NEXT = "next"
    """Premier rapport connu du bassin, ou `seq` suivant."""
    GAP = "gap"
    """Accepté ; des `seq` manquent avant lui."""
    GAP_FILLED = "gap_filled"
    """Accepté ; comble un trou signalé plus tôt."""
    BEHIND = "behind"
    """`seq` déjà dépassé, même démarrage : doublon ou rejeu suspect, à trancher par le dépôt."""
    PREVIOUS_BOOT = "previous_boot"
    """Accepté ; rapport d'un démarrage précédent, rejoué en retard."""
    RESET = "reset"
    """Accepté ; nouveau démarrage dont le `seq` recule : compteur réinitialisé."""


@dataclass(frozen=True)
class Check:
    verdict: Verdict
    missing: tuple[int, int] | None = None
    """Pour `GAP` : premier et dernier `seq` manquants."""


@dataclass
class _TankSequence:
    seq: int
    boot_id: UUID
    boots: set[UUID] = field(default_factory=set)
    missing: set[int] = field(default_factory=set)


class SequenceTracker:
    def __init__(self) -> None:
        self._tanks: dict[str, _TankSequence] = {}

    def restore(self, tank: str, seq: int, boot_id: UUID, boots: set[UUID]) -> None:
        """État d'un bassin relu en base : dernier rapport (par fenêtre) et démarrages connus."""
        self._tanks[tank] = _TankSequence(seq, boot_id, boots | {boot_id})

    def check(self, tank: str, seq: int, boot_id: UUID) -> Check:
        """Classe un rapport, sans modifier l'état (voir `accept`)."""
        state = self._tanks.get(tank)
        if state is None:
            return Check(Verdict.NEXT)
        if boot_id != state.boot_id:
            if boot_id in state.boots:
                return Check(Verdict.PREVIOUS_BOOT)
            if seq <= state.seq:
                return Check(Verdict.RESET)
        elif seq <= state.seq:
            if seq in state.missing:
                return Check(Verdict.GAP_FILLED)
            return Check(Verdict.BEHIND)
        if seq == state.seq + 1:
            return Check(Verdict.NEXT)
        return Check(Verdict.GAP, missing=(state.seq + 1, seq - 1))

    def accept(self, tank: str, seq: int, boot_id: UUID, check: Check) -> None:
        """Enregistre un rapport accepté (écrit en base) après `check`."""
        state = self._tanks.get(tank)
        if state is None:
            self._tanks[tank] = _TankSequence(seq, boot_id, {boot_id})
            return
        match check.verdict:
            case Verdict.NEXT | Verdict.GAP | Verdict.RESET:
                if check.verdict is Verdict.GAP and check.missing is not None:
                    first, last = check.missing
                    if last - first < MAX_TRACKED_GAP:
                        state.missing.update(range(first, last + 1))
                if check.verdict is Verdict.RESET:
                    state.missing.clear()
                state.seq, state.boot_id = seq, boot_id
                state.boots.add(boot_id)
            case Verdict.GAP_FILLED:
                state.missing.discard(seq)
            case Verdict.PREVIOUS_BOOT | Verdict.BEHIND:
                pass

    def missing(self, tank: str) -> set[int]:
        state = self._tanks.get(tank)
        return set(state.missing) if state else set()
