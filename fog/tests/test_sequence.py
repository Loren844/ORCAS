import uuid

from orca_fog.sequence import MAX_TRACKED_GAP, SequenceTracker, Verdict

A = uuid.UUID(int=1)
B = uuid.UUID(int=2)
C = uuid.UUID(int=3)


def feed(tracker: SequenceTracker, seq: int, boot: uuid.UUID = A) -> Verdict:
    check = tracker.check("a1", seq, boot)
    if check.verdict is not Verdict.BEHIND:
        tracker.accept("a1", seq, boot, check)
    return check.verdict


def test_premier_rapport_puis_suivants() -> None:
    t = SequenceTracker()
    assert [feed(t, s) for s in (7, 8, 9)] == [Verdict.NEXT] * 3


def test_doublon_ou_retour_en_arriere_meme_demarrage() -> None:
    t = SequenceTracker()
    feed(t, 1)
    feed(t, 2)
    assert t.check("a1", 2, A).verdict is Verdict.BEHIND
    assert t.check("a1", 1, A).verdict is Verdict.BEHIND
    assert t.check("a1", 3, A).verdict is Verdict.NEXT


def test_trou_signale_puis_comble() -> None:
    t = SequenceTracker()
    feed(t, 1)
    check = t.check("a1", 5, A)
    assert (check.verdict, check.missing) == (Verdict.GAP, (2, 4))
    t.accept("a1", 5, A, check)
    assert t.missing("a1") == {2, 3, 4}
    assert feed(t, 3) is Verdict.GAP_FILLED
    assert t.missing("a1") == {2, 4}
    # Comblé une fois : un second envoi du même seq est un retour en arrière.
    assert t.check("a1", 3, A).verdict is Verdict.BEHIND
    assert feed(t, 6) is Verdict.NEXT


def test_trou_trop_grand_signale_sans_memoriser() -> None:
    t = SequenceTracker()
    feed(t, 1)
    assert feed(t, MAX_TRACKED_GAP + 10) is Verdict.GAP
    assert t.missing("a1") == set()


def test_redemarrage_seq_continu() -> None:
    t = SequenceTracker()
    feed(t, 1)
    feed(t, 2)
    assert feed(t, 3, B) is Verdict.NEXT


def test_compteur_reinitialise_avec_nouveau_boot_id() -> None:
    t = SequenceTracker()
    feed(t, 40)
    assert feed(t, 1, B) is Verdict.RESET
    assert feed(t, 2, B) is Verdict.NEXT


def test_rapport_tamponne_d_un_demarrage_precedent() -> None:
    t = SequenceTracker()
    feed(t, 1, A)
    feed(t, 5, B)
    assert feed(t, 2, A) is Verdict.PREVIOUS_BOOT
    # L'état courant reste celui du dernier démarrage.
    assert t.check("a1", 6, B).verdict is Verdict.NEXT


def test_etat_restaure_depuis_la_base() -> None:
    t = SequenceTracker()
    t.restore("a1", 10, B, {A})
    assert t.check("a1", 11, B).verdict is Verdict.NEXT
    assert t.check("a1", 10, B).verdict is Verdict.BEHIND
    assert t.check("a1", 3, A).verdict is Verdict.PREVIOUS_BOOT
    assert t.check("a1", 3, C).verdict is Verdict.RESET


def test_bassins_independants() -> None:
    t = SequenceTracker()
    feed(t, 5)
    assert t.check("a2", 1, A).verdict is Verdict.NEXT
