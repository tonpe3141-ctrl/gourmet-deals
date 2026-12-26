#!/usr/bin/env python3
"""
外食チェーンお得まとめ (gourmet-deals) 検証・ビルド・公開スクリプト

使い方:
  python3 scripts/deals.py prepare
  python3 scripts/deals.py build --in /tmp/ag_gourmet_data.json
  python3 scripts/deals.py publish
"""

from __future__ import annotations

import argparse
import datetime as dt
import json
import re
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parent.parent
TEMPLATE_HTML = ROOT / "template" / "index.html"
DOCS_DIR = ROOT / "docs"
OUT_HTML = DOCS_DIR / "index.html"
OUT_JSON = DOCS_DIR / "data.json"
NOJEKYLL = DOCS_DIR / ".nojekyll"
PREV_TMP = Path("/tmp/ag_gourmet_prev.json")

JST = dt.timezone(dt.timedelta(hours=9))

ALLOWED_CATS = {
    "ファミレス",
    "ファストフード",
    "回転寿司",
    "ピザ",
    "和食・丼",
    "中華・ラーメン",
    "カフェ・スイーツ",
    "その他",
}

EMOJI_RE = re.compile(
    "["
    "\U0001F300-\U0001FAFF"
    "\U00002600-\U000027BF"
    "\U0001F1E6-\U0001F1FF"
    "]",
    flags=re.UNICODE,
)

DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
ID_RE = re.compile(r"^[A-Za-z0-9_-]+$")


def today_jst() -> dt.date:
    return dt.datetime.now(JST).date()


def now_jst_iso() -> str:
    return dt.datetime.now(JST).isoformat(timespec="seconds")


def parse_date(s: str, label: str, errors: list[str]) -> dt.date | None:
    if not isinstance(s, str) or not DATE_RE.match(s):
        errors.append(f"{label}: YYYY-MM-DD 形式ではありません ({s!r})")
        return None
    try:
        return dt.date.fromisoformat(s)
    except ValueError:
        errors.append(f"{label}: 不正な日付です ({s!r})")
        return None


def load_existing() -> dict[str, Any] | None:
    if not OUT_JSON.exists():
        return None
    try:
        return json.loads(OUT_JSON.read_text(encoding="utf-8"))
    except Exception as exc:
        print(f"[WARN] 既存 {OUT_JSON} の読み込みに失敗: {exc}", file=sys.stderr)
        return None


def cmd_prepare(_args: argparse.Namespace) -> int:
    today = today_jst()
    weekday_ja = "月火水木金土日"[today.weekday()]
    print(f"=== 本日 (JST): {today.isoformat()} ({weekday_ja}) ===")
    print(f"14日前の境界（これより前に終了したものは削除）: {(today - dt.timedelta(days=14)).isoformat()}")
    print(f"8週間後の境界（これより後に開始するものは除外）: {(today + dt.timedelta(days=56)).isoformat()}")

    existing = load_existing()
    if not existing:
        print("\n既存データなし（初回構築）")
        PREV_TMP.write_text(json.dumps({"asof": "", "deals": [], "regular": []}, ensure_ascii=False, indent=2), encoding="utf-8")
        print(f"空の前回データを {PREV_TMP} に書き出しました。")
        return 0

    PREV_TMP.write_text(json.dumps(existing, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"\n前回更新日: {existing.get('asof', '不明')}")
    deals = existing.get("deals", [])
    regular = existing.get("regular", [])
    cutoff = today - dt.timedelta(days=14)
    print(f"既存 deals: {len(deals)} 件 / regular: {len(regular)} 件")

    expired_count = 0
    for d in deals:
        end_s = d.get("end", "")
        mark = ""
        try:
            end_d = dt.date.fromisoformat(end_s)
            if end_d < cutoff:
                mark = " [自動削除対象: 14日以上前に終了]"
                expired_count += 1
            elif end_d < today:
                mark = " [終了済み・保持]"
        except Exception:
            mark = " [日付不正]"
        print(f"  - {d.get('id')} | {d.get('chain')} | {d.get('start')}〜{end_s} | {d.get('title')}{mark}")

    print(f"\n自動削除対象: {expired_count} 件")
    print(f"前回データの全文を {PREV_TMP} に保存しました。")
    return 0


def validate_src(src: Any, label: str, errors: list[str]) -> None:
    if not isinstance(src, dict):
        errors.append(f"{label}.src: オブジェクトである必要があります")
        return
    n = src.get("n")
    u = src.get("u")
    if not isinstance(n, str) or not n.strip():
        errors.append(f"{label}.src.n: 媒体名が空です")
    if not isinstance(u, str) or not (u.startswith("http://") or u.startswith("https://")):
        errors.append(f"{label}.src.u: http(s):// で始まるURLを指定してください ({u!r})")


def validate_and_normalize(
    data: dict[str, Any],
    existing: dict[str, Any] | None,
    sync_is_new: bool,
) -> tuple[dict[str, Any], list[str], list[str], list[str]]:
    """
    検証＆正規化を実行。
    戻り値: (normalized_data, errors, added_ids, removed_ids)
    """
    errors: list[str] = []
    if not isinstance(data, dict):
        return {}, ["ルートは JSON オブジェクトである必要があります"], [], []

    asof_s = data.get("asof")
    asof_d = parse_date(asof_s, "asof", errors)
    if asof_d is None:
        asof_d = today_jst()

    headline = data.get("headline")
    if not isinstance(headline, str) or not headline.strip():
        errors.append("headline: 空にできません")
    else:
        if len(headline.strip()) > 40:
            errors.append(f"headline: 40字以内にしてください（現在 {len(headline.strip())} 字: {headline}）")
        if EMOJI_RE.search(headline):
            errors.append(f"headline: 絵文字は使用禁止です ({headline})")

    lede = data.get("lede")
    if not isinstance(lede, str) or not lede.strip():
        errors.append("lede: 空にできません")

    raw_deals = data.get("deals")
    if not isinstance(raw_deals, list):
        errors.append("deals: 配列である必要があります")
        raw_deals = []

    cutoff_past = asof_d - dt.timedelta(days=14)
    cutoff_future = asof_d + dt.timedelta(days=56)

    prev_deals_map: dict[str, dict[str, Any]] = {}
    if existing and isinstance(existing.get("deals"), list):
        for pd in existing["deals"]:
            if isinstance(pd, dict) and isinstance(pd.get("id"), str):
                prev_deals_map[pd["id"]] = pd

    seen_ids: set[str] = set()
    cleaned_deals: list[dict[str, Any]] = []
    auto_dropped_expired: list[str] = []

    for idx, d in enumerate(raw_deals):
        label = f"deals[{idx}]"
        if not isinstance(d, dict):
            errors.append(f"{label}: オブジェクトである必要があります")
            continue

        did = d.get("id")
        if not isinstance(did, str) or not ID_RE.match(did):
            errors.append(f"{label}.id: 英数字・ハイフン・アンダースコアのみで指定してください ({did!r})")
            continue
        if did in seen_ids:
            errors.append(f"{label}.id: 重複しています ({did})")
            continue
        seen_ids.add(did)

        for field in ("chain", "title", "deal", "big", "detail", "cond", "how"):
            v = d.get(field)
            if not isinstance(v, str) or not v.strip():
                errors.append(f"{label}.{field} ({did}): 空にできません")

        cat = d.get("cat")
        if cat not in ALLOWED_CATS:
            errors.append(f"{label}.cat ({did}): 規定カテゴリ外です ({cat!r})")

        start_d = parse_date(d.get("start"), f"{label}.start ({did})", errors)
        end_d = parse_date(d.get("end"), f"{label}.end ({did})", errors)
        if start_d and end_d:
            if start_d > end_d:
                errors.append(f"{label} ({did}): start ({start_d}) > end ({end_d})")
            if end_d < cutoff_past:
                auto_dropped_expired.append(f"{did} ({d.get('chain')}: 〜{end_d})")
                continue
            if start_d > cutoff_future:
                errors.append(f"{label} ({did}): 開始日 ({start_d}) が8週間以上先です（対象外）")

        if not isinstance(d.get("kids"), bool):
            errors.append(f"{label}.kids ({did}): true/false のブール値にしてください")
        if not isinstance(d.get("isNew"), bool):
            errors.append(f"{label}.isNew ({did}): true/false のブール値にしてください")

        validate_src(d.get("src"), f"{label} ({did})", errors)

        item = {
            "id": did,
            "chain": str(d.get("chain", "")).strip(),
            "cat": cat,
            "title": str(d.get("title", "")).strip(),
            "deal": str(d.get("deal", "")).strip(),
            "big": str(d.get("big", "")).strip(),
            "start": str(d.get("start", "")).strip(),
            "end": str(d.get("end", "")).strip(),
            "detail": str(d.get("detail", "")).strip(),
            "cond": str(d.get("cond", "")).strip(),
            "how": str(d.get("how", "")).strip(),
            "kids": bool(d.get("kids", False)),
            "isNew": bool(d.get("isNew", False)),
            "src": {
                "n": str((d.get("src") or {}).get("n", "")).strip(),
                "u": str((d.get("src") or {}).get("u", "")).strip(),
            },
        }
        if sync_is_new and existing is not None:
            item["isNew"] = did not in prev_deals_map

        cleaned_deals.append(item)

    if auto_dropped_expired:
        print(f"[INFO] 終了から14日以上経過した項目を自動除外しました: {len(auto_dropped_expired)} 件")
        for x in auto_dropped_expired:
            print(f"  - {x}")

    raw_regular = data.get("regular", [])
    if not isinstance(raw_regular, list):
        errors.append("regular: 配列である必要があります")
        raw_regular = []

    seen_reg_ids: set[str] = set()
    cleaned_regular: list[dict[str, Any]] = []
    for idx, r in enumerate(raw_regular):
        label = f"regular[{idx}]"
        if not isinstance(r, dict):
            errors.append(f"{label}: オブジェクトである必要があります")
            continue
        rid = r.get("id")
        if not isinstance(rid, str) or not ID_RE.match(rid):
            errors.append(f"{label}.id: 英数字・ハイフン・アンダースコアのみで指定してください ({rid!r})")
            continue
        if rid in seen_reg_ids:
            errors.append(f"{label}.id: 重複しています ({rid})")
            continue
        seen_reg_ids.add(rid)

        for field in ("chain", "day", "title", "big", "detail", "cond", "how"):
            v = r.get(field)
            if not isinstance(v, str) or not v.strip():
                errors.append(f"{label}.{field} ({rid}): 空にできません")

        cat = r.get("cat")
        if cat not in ALLOWED_CATS:
            errors.append(f"{label}.cat ({rid}): 規定カテゴリ外です ({cat!r})")

        if not isinstance(r.get("kids"), bool):
            errors.append(f"{label}.kids ({rid}): true/false のブール値にしてください")

        validate_src(r.get("src"), f"{label} ({rid})", errors)

        days_of_month = r.get("daysOfMonth")
        if days_of_month is not None:
            if not isinstance(days_of_month, list) or not all(isinstance(x, int) and 1 <= x <= 31 for x in days_of_month):
                errors.append(f"{label}.daysOfMonth ({rid}): 1〜31の整数配列にしてください")

        reg_item: dict[str, Any] = {
            "id": rid,
            "chain": str(r.get("chain", "")).strip(),
            "cat": cat,
            "day": str(r.get("day", "")).strip(),
            "title": str(r.get("title", "")).strip(),
            "big": str(r.get("big", "")).strip(),
            "detail": str(r.get("detail", "")).strip(),
            "cond": str(r.get("cond", "")).strip(),
            "how": str(r.get("how", "")).strip(),
            "kids": bool(r.get("kids", False)),
            "src": {
                "n": str((r.get("src") or {}).get("n", "")).strip(),
                "u": str((r.get("src") or {}).get("u", "")).strip(),
            },
        }
        if days_of_month is not None:
            reg_item["daysOfMonth"] = days_of_month
        cleaned_regular.append(reg_item)

    valid_deal_ids = {d["id"] for d in cleaned_deals}
    raw_top3 = data.get("top3")
    cleaned_top3: list[str] = []
    if raw_top3 is not None:
        if not isinstance(raw_top3, list):
            errors.append("top3: deals の id 文字列の配列にしてください")
        else:
            for tid in raw_top3:
                if not isinstance(tid, str) or tid not in valid_deal_ids:
                    errors.append(f"top3: deals に存在しない id が含まれています ({tid!r})")
                elif tid not in cleaned_top3:
                    cleaned_top3.append(tid)
            cleaned_top3 = cleaned_top3[:3]

    # top3 が未指定なら、開催中かつ子連れ◎優先で最大3件を自動選出
    if not cleaned_top3 and cleaned_deals:
        active = [
            d for d in cleaned_deals
            if d["start"] <= asof_d.isoformat() <= d["end"]
        ]
        pool = active if active else cleaned_deals
        pool_sorted = sorted(
            pool,
            key=lambda x: (not x["kids"], not x["isNew"], x["end"]),
        )
        cleaned_top3 = [d["id"] for d in pool_sorted[:3]]

    active_count = sum(1 for d in cleaned_deals if d["start"] <= asof_d.isoformat() <= d["end"])
    upcoming_count = sum(1 for d in cleaned_deals if d["start"] > asof_d.isoformat())
    new_count = sum(1 for d in cleaned_deals if d["isNew"])
    kids_count = sum(1 for d in cleaned_deals if d["kids"] and d["end"] >= asof_d.isoformat())

    normalized = {
        "asof": asof_d.isoformat(),
        "updatedAtJst": now_jst_iso(),
        "headline": str(headline or "").strip(),
        "lede": str(lede or "").strip(),
        "top3": cleaned_top3,
        "stats": {
            "total": len(cleaned_deals),
            "active": active_count,
            "upcoming": upcoming_count,
            "new": new_count,
            "kids": kids_count,
            "regular": len(cleaned_regular),
        },
        "deals": cleaned_deals,
        "regular": cleaned_regular,
    }

    # 任意メタ（経路A〜Dの収集件数など）
    if isinstance(data.get("sourcesSummary"), dict):
        normalized["sourcesSummary"] = data["sourcesSummary"]

    new_ids_set = {d["id"] for d in cleaned_deals}
    prev_ids_set = set(prev_deals_map.keys())
    added_ids = sorted(new_ids_set - prev_ids_set)
    removed_ids = sorted(prev_ids_set - new_ids_set)

    return normalized, errors, added_ids, removed_ids


def check_html_script_syntax(html_text: str) -> None:
    scripts = re.findall(r"<script(?:\s[^>]*)?>(.*?)</script>", html_text, flags=re.DOTALL | re.IGNORECASE)
    if not scripts:
        raise RuntimeError("HTML 内に <script> タグが見つかりません")

    for idx, code in enumerate(scripts):
        if not code.strip():
            continue
        with tempfile.NamedTemporaryFile("w", suffix=".js", encoding="utf-8", delete=False) as tf:
            tf.write(code)
            tmp_path = Path(tf.name)
        try:
            proc = subprocess.run(["node", "--check", str(tmp_path)], capture_output=True, text=True)
            if proc.returncode != 0:
                raise RuntimeError(f"<script>[{idx}] の構文チェック失敗:\n{proc.stderr}")
        finally:
            tmp_path.unlink(missing_ok=True)


def cmd_build(args: argparse.Namespace) -> int:
    in_path = Path(args.input)
    if not in_path.exists():
        print(f"[ERROR] 入力ファイルが見つかりません: {in_path}", file=sys.stderr)
        return 1

    try:
        raw = json.loads(in_path.read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:
        print(f"[ERROR] JSON パース失敗: {exc}", file=sys.stderr)
        return 1

    existing = load_existing()
    normalized, errors, added_ids, removed_ids = validate_and_normalize(
        raw,
        existing=existing,
        sync_is_new=not args.no_sync_is_new,
    )

    if errors:
        print(f"[ERROR] バリデーションエラーが {len(errors)} 件あります:", file=sys.stderr)
        for e in errors:
            print(f"  - {e}", file=sys.stderr)
        return 1

    if not TEMPLATE_HTML.exists():
        print(f"[ERROR] テンプレートが見つかりません: {TEMPLATE_HTML}", file=sys.stderr)
        return 1

    template_text = TEMPLATE_HTML.read_text(encoding="utf-8")
    placeholder = "/*__GOURMET_DATA__*/{}"
    if placeholder not in template_text:
        print(f"[ERROR] テンプレートにプレースホルダ {placeholder} が見つかりません", file=sys.stderr)
        return 1

    json_str = json.dumps(normalized, ensure_ascii=False, indent=2)
    safe_json_for_html = json_str.replace("</", "<\\/")
    built_html = template_text.replace(placeholder, safe_json_for_html, 1)

    try:
        check_html_script_syntax(built_html)
    except Exception as exc:
        print(f"[ERROR] {exc}", file=sys.stderr)
        return 1

    DOCS_DIR.mkdir(parents=True, exist_ok=True)
    OUT_JSON.write_text(json_str + "\n", encoding="utf-8")
    OUT_HTML.write_text(built_html, encoding="utf-8")
    NOJEKYLL.touch()

    s = normalized["stats"]
    print("=== ビルド＆構文チェック成功 ===")
    print(f"基準日: {normalized['asof']} / 更新時刻: {normalized['updatedAtJst']}")
    print(f"見出し: {normalized['headline']}")
    print(f"件数: 全{s['total']}件（開催中 {s['active']} / 予定 {s['upcoming']} / 新着 {s['new']} / 子連れ◎ {s['kids']} / 定例 {s['regular']}）")
    print(f"追加 ({len(added_ids)}件): {', '.join(added_ids) if added_ids else 'なし'}")
    print(f"削除 ({len(removed_ids)}件): {', '.join(removed_ids) if removed_ids else 'なし'}")
    print(f"出力: {OUT_HTML} / {OUT_JSON}")
    return 0


def cmd_publish(args: argparse.Namespace) -> int:
    if not OUT_HTML.exists() or not OUT_JSON.exists():
        print("[ERROR] docs/index.html または docs/data.json がありません。先に build を実行してください。", file=sys.stderr)
        return 1

    data = json.loads(OUT_JSON.read_text(encoding="utf-8"))
    asof = data.get("asof", today_jst().isoformat())
    msg = args.message or f"Update gourmet deals ({asof})"

    def run(cmd: list[str]) -> subprocess.CompletedProcess[str]:
        return subprocess.run(cmd, cwd=ROOT, capture_output=True, text=True)

    r_add = run(["git", "add", "docs/index.html", "docs/data.json", "docs/.nojekyll"])
    if r_add.returncode != 0:
        print(f"[ERROR] git add 失敗:\n{r_add.stderr}", file=sys.stderr)
        return 1

    r_diff = run(["git", "diff", "--cached", "--quiet"])
    if r_diff.returncode == 0:
        print("[INFO] 公開ファイルに差分がないため、コミット・push をスキップしました。")
        return 0

    r_commit = run(["git", "commit", "-m", msg])
    if r_commit.returncode != 0:
        print(f"[ERROR] git commit 失敗:\n{r_commit.stderr}", file=sys.stderr)
        return 1

    r_push = run(["git", "push", "origin", "main"])
    if r_push.returncode != 0:
        print(f"[ERROR] git push 失敗:\n{r_push.stderr}", file=sys.stderr)
        return 1

    print("=== GitHub Pages へ公開しました ===")
    print("公開ページ: https://tonpe3141-ctrl.github.io/gourmet-deals/")
    print("連携用JSON: https://tonpe3141-ctrl.github.io/gourmet-deals/data.json")
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description="外食チェーンお得まとめ ビルド＆公開ツール")
    sub = parser.add_subparsers(dest="cmd", required=True)

    p_prep = sub.add_parser("prepare", help="今日の日付(JST)と既存データを確認")
    p_prep.set_defaults(func=cmd_prepare)

    p_build = sub.add_parser("build", help="JSON検証・HTMLビルド・node構文チェック")
    p_build.add_argument("--in", dest="input", required=True, help="入力JSONファイルパス")
    p_build.add_argument("--no-sync-is-new", action="store_true", help="isNewの自動同期を行わない")
    p_build.set_defaults(func=cmd_build)

    p_pub = sub.add_parser("publish", help="docs/ をコミット＆pushしてGitHub Pagesを更新")
    p_pub.add_argument("--message", "-m", default="", help="コミットメッセージ")
    p_pub.set_defaults(func=cmd_publish)

    args = parser.parse_args()
    return args.func(args)


if __name__ == "__main__":
    raise SystemExit(main())
