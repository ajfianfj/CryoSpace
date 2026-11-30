from datetime import UTC, datetime, timedelta
from pathlib import Path

from conftest import MakeCtx, write_file

from cryospace import win32
from cryospace.model import Category, Status, Text
from cryospace.sources.cache_rules import CacheRule, CacheRuleSource


def _rule(rule_id: str, category: Category, paths: list[str], min_age_hours: int = 0) -> CacheRule:
    return CacheRule(
        id=rule_id,
        category=category,
        paths=tuple(paths),
        min_age_hours=min_age_hours,
        title=Text("标题", "Title"),
        explanation=Text("说明", "Explanation"),
        caveat=Text("注意", "Caveat") if category is Category.SHADER_CACHE else None,
    )


def test_temp_rule_counts_only_old_files(make_ctx: MakeCtx, fake_env: dict[str, str]) -> None:
    temp = Path(fake_env["TEMP"])
    write_file(temp / "old.tmp", 8192, age=timedelta(days=3))
    write_file(temp / "new.tmp", 8192, age=timedelta(0))
    src = CacheRuleSource([_rule("user-temp", Category.SAFE_DELETE, ["%TEMP%"], 24)])
    ctx = make_ctx(now=datetime.now(UTC))
    [item] = src.scan(ctx)
    assert item.bytes == win32.round_to_cluster(8192, win32.cluster_size(temp))
    assert item.status is Status.MEASURED
    assert item.default_checked


def test_steamlib_token_yields_one_item_per_library(make_ctx: MakeCtx, tmp_path: Path) -> None:
    root, lib2 = tmp_path / "Steam", tmp_path / "Lib2"
    (root / "steamapps").mkdir(parents=True)
    esc = str(lib2).replace("\\", "\\\\")
    (root / "steamapps" / "libraryfolders.vdf").write_text(
        f'"libraryfolders" {{ "1" {{ "path" "{esc}" }} }}', encoding="utf-8"
    )
    write_file(root / "steamapps" / "shadercache" / "1" / "a.bin", 5000)
    write_file(lib2 / "steamapps" / "shadercache" / "2" / "b.bin", 5000)
    src = CacheRuleSource(
        [_rule("shader-steam", Category.SHADER_CACHE, ["{steamlib}\\steamapps\\shadercache"])]
    )
    items = list(src.scan(make_ctx(steam_root=root)))
    assert len(items) == 2
    assert len({i.id for i in items}) == 2
    assert all(i.id.startswith("shader-steam-") for i in items)
    assert all(i.frees_drive == tmp_path.drive[:1].upper() for i in items)


def test_shader_cache_is_not_default_checked_and_has_caveat(
    make_ctx: MakeCtx, fake_env: dict[str, str]
) -> None:
    write_file(Path(fake_env["LOCALAPPDATA"]) / "D3DSCache" / "x.bin", 5000)
    src = CacheRuleSource(
        [_rule("shader-d3d", Category.SHADER_CACHE, ["%LOCALAPPDATA%\\D3DSCache"])]
    )
    [item] = src.scan(make_ctx())
    assert not item.default_checked
    assert item.caveat is not None


def test_empty_or_missing_folders_produce_no_item(
    make_ctx: MakeCtx, fake_env: dict[str, str]
) -> None:
    (Path(fake_env["LOCALAPPDATA"]) / "Empty").mkdir()
    src = CacheRuleSource(
        [
            _rule("empty", Category.SAFE_DELETE, ["%LOCALAPPDATA%\\Empty"]),
            _rule("missing", Category.SAFE_DELETE, ["%LOCALAPPDATA%\\Nope"]),
            _rule("unset-var", Category.SAFE_DELETE, ["%NOT_A_VAR%\\x"]),
            _rule("steam-none", Category.SAFE_DELETE, ["{steamlib}\\steamapps\\temp"]),
        ]
    )
    assert list(src.scan(make_ctx())) == []


def test_default_rules_all_have_zh_and_en_text() -> None:
    rules = CacheRuleSource.load_default().rules
    assert len(rules) >= 13
    for r in rules:
        for t in (r.title, r.explanation, *([r.caveat] if r.caveat else [])):
            assert t.zh.strip() and t.en.strip(), r.id


def test_default_rules_ids_are_unique() -> None:
    ids = [r.id for r in CacheRuleSource.load_default().rules]
    assert len(ids) == len(set(ids))


def test_default_check_follows_category() -> None:
    for r in CacheRuleSource.load_default().rules:
        assert r.category in (Category.SAFE_DELETE, Category.SHADER_CACHE)


def test_items_carry_measured_paths_and_min_age(
    make_ctx: MakeCtx, fake_env: dict[str, str]
) -> None:
    temp = Path(fake_env["TEMP"])
    write_file(temp / "old.tmp", 8192, age=timedelta(days=3))
    src = CacheRuleSource([_rule("user-temp", Category.SAFE_DELETE, ["%TEMP%", "%NOPE%"], 24)])
    [item] = src.scan(make_ctx(now=datetime.now(UTC)))
    assert item.paths == (str(temp),)
    assert item.min_age_hours == 24
