from pattern.revisions import build_revision, save_frozen_revision


def freeze_pattern(db, value):
    revision = build_revision(value)
    created = save_frozen_revision(db, revision)
    return (201 if created else 200), revision.payload()
