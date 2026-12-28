"""会话产物读取路由：模型 / 预览 / 版本 / 拆件 / 可打印性 / 导出 / 结果。

P2 从 server.py 拆出。共享状态来自 app_state（DATA / session_dir / EXT_MIME）。
"""
import json
import os

from fastapi import APIRouter, HTTPException
from fastapi.responses import FileResponse

import mesh_postprocess
import model_versions
from app_state import DATA, EXT_MIME, SESSION_ID_RE, session_dir

router = APIRouter()


@router.get("/api/works")
def local_works():
    """Only finished work is listed. No keys, absolute paths or chat history."""
    items = []
    for folder in os.scandir(DATA):
        sid = folder.name
        if not SESSION_ID_RE.fullmatch(sid) or not folder.is_dir(follow_symlinks=False):
            continue
        for kind in ("model", "model_relief"):
            directory = os.path.join(folder.path, kind)
            path = os.path.join(directory, "mesh.glb")
            try:
                modified = os.stat(path).st_mtime
                if not os.path.isfile(os.path.join(directory, "mesh.stl")):
                    continue
            except OSError:
                continue
            try:
                with open(os.path.join(directory, "_build.json"), encoding="utf-8") as f:
                    index = int(json.load(f).get("image_index", 0))
            except (OSError, ValueError, TypeError):
                index = 0
            picture = f"previews/img_{index}.png"
            items.append({
                "session": sid, "relief": kind == "model_relief", "index": index,
                "picture": f"/api/data/{sid}/{picture}" if os.path.isfile(os.path.join(folder.path, picture)) else "",
                "updated": int(modified * 1000),
            })
    return {"works": sorted(items, key=lambda item: item["updated"], reverse=True)[:30]}


@router.get("/api/sessions/{sid}/model/versions")
def list_model_versions(sid: str):
    """这个会话里保存下来的历史模型（新→旧）。"""
    sd = session_dir(sid)
    return {"session_id": sid, "versions": model_versions.list_versions(sd)}


@router.post("/api/sessions/{sid}/model/versions/{version_id}/activate")
def activate_model_version(sid: str, version_id: str):
    """把某个历史版本切回当前（当前这版会自动归档，不会丢）。"""
    sd = session_dir(sid)
    if not model_versions.activate(sd, version_id):
        raise HTTPException(404, "没有这个历史版本")
    return {"ok": True, "session_id": sid, "version": version_id,
            "model_url": f"/api/export/{sid}/glb"}


@router.get("/api/sessions/{sid}/model")
def get_session_model(sid: str):
    """Report whether a session already has a finished 3D model.

    The studio page used to forget everything after a reload, so an already
    built model looked like it had never been generated.
    """
    sd = session_dir(sid)
    model_dir = os.path.join(sd, "model")

    def _has(name: str) -> bool:
        candidate = os.path.join(model_dir, name)
        return os.path.isfile(candidate) and os.path.getsize(candidate) > 0

    if not _has("mesh.glb"):
        return {"session_id": sid, "exists": False}
    # Which picture the model was built from.  The workbench compares it
    # with the design the visitor picked, so an older model is not passed
    # off as the model of the current one.
    image_index = None
    try:
        with open(os.path.join(model_dir, "_build.json"), "r", encoding="utf-8") as handle:
            built = json.load(handle)
        if isinstance(built.get("image_index"), int):
            image_index = int(built["image_index"])
    except Exception:
        image_index = None
    return {
        "session_id": sid,
        "exists": True,
        "glb_url": f"/api/export/{sid}/glb",
        "stl_url": f"/api/export/{sid}/stl" if _has("mesh.stl") else None,
        "obj_url": f"/api/export/{sid}/obj" if _has("mesh.obj") else None,
        "image_index": image_index,
        "raw_url": next((f"/api/data/{sid}/model/{name}" for name in
                         ("model_pbr.glb", "model.glb") if _has(name)), None),
        # The print prep scales the Z axis to the requested height, so a
        # finished model stands upright with Z as its height.
        "up_axis": "z",
    }


@router.get("/api/sessions/{sid}/previews")
def get_session_previews(sid: str):
    """List the preview pictures a session produced.

    The workbench opens straight from a chat, where only the session id is
    known. The full result endpoint embeds every picture as base64, which is
    far too heavy to fetch just to learn which pictures exist, so this one
    only reports their paths.
    """
    sd = session_dir(sid)
    preview_dir = os.path.join(sd, "previews")
    items = []
    if os.path.isdir(preview_dir):
        for fname in sorted(os.listdir(preview_dir)):
            if not fname.startswith("img_") or not fname.endswith(".png"):
                continue
            try:
                index = int(fname[4:-4])
            except ValueError:
                continue
            items.append({"index": index, "path": f"/api/data/{sid}/previews/{fname}"})
    items.sort(key=lambda item: item["index"])
    # A session that starts with an uploaded picture keeps the upload in
    # img_0.png and writes the generated designs next to it from img_1.png.
    # The workbench has to know that, otherwise "design 1" is really the
    # picture the visitor uploaded.
    # The upload marker and the picture itself have to agree: a session that
    # was cleaned up can keep its marker while img_0.png is already gone.
    # Reporting "uploaded" for a picture that is not there sends the client
    # down the image-to-image route with a reference the server cannot use.
    uploaded_index = 0 if (
        os.path.isfile(os.path.join(sd, "_source.json"))
        and os.path.isfile(os.path.join(preview_dir, "img_0.png"))
    ) else -1
    return {"session_id": sid, "previews": items, "uploaded_index": uploaded_index}


@router.get("/api/sessions/{sid}/parts")
def session_parts(sid: str):
    """Split a finished model into its separate bodies and export each one.

    An AI generated model often arrives as several disconnected bodies (a
    figure and its base, an arm that was not merged with the torso, ...).
    The web workbench can animate them apart, but to *print* them separately
    every body needs its own file. This endpoint writes one GLB and one STL
    per body and reports what each of them is.
    """
    import trimesh

    sd = session_dir(sid)
    # The printable body is what the visitor can actually print, so the
    # parts are split from it.  The viewer GLB keeps the paint and the
    # original shells, and would report a few hundred loose pieces.
    mesh_path = os.path.join(sd, "model", "mesh.stl")
    if not os.path.isfile(mesh_path):
        mesh_path = os.path.join(sd, "model", "mesh.glb")
    if not os.path.isfile(mesh_path):
        raise HTTPException(404, "模型还没有生成，暂时无法拆分零件")

    out_dir = os.path.join(sd, "parts")
    manifest_path = os.path.join(out_dir, "parts.json")
    # The split only has to run again when the model itself changed.
    try:
        mesh_mtime = os.path.getmtime(mesh_path)
        manifest_mtime = os.path.getmtime(manifest_path)
    except OSError:
        mesh_mtime = manifest_mtime = 0.0

    if manifest_mtime >= mesh_mtime and os.path.isfile(manifest_path):
        try:
            with open(manifest_path, encoding="utf-8") as handle:
                cached = json.load(handle)
            if cached.get("sessionId") == sid:
                return cached
        except (OSError, json.JSONDecodeError):
            pass

    try:
        mesh = trimesh.load(mesh_path, force="mesh")
    except Exception as exc:
        raise HTTPException(500, f"模型读取失败：{exc}") from exc

    groups = mesh_postprocess._face_groups(mesh)
    if not groups:
        raise HTTPException(500, "模型没有可拆分的几何体")

    os.makedirs(out_dir, exist_ok=True)
    parts = []
    # A body that is smaller than half a millimetre is a rendering speck,
    # not a part a user could print. The cloud generators leave a few of
    # those behind, and listing them would only add noise to the panel.
    min_extent_mm = 0.5
    # The biggest body first: it is the part a user prints as the main
    # figure, the rest are accessories.
    ordered = sorted(groups, key=len, reverse=True)
    for group in ordered:
        try:
            part = mesh_postprocess._select_faces(mesh, group)
        except Exception as exc:
            print(f"[parts] body skipped: {exc}", flush=True)
            continue
        if part is None or len(part.faces) == 0:
            continue
        if max([float(value) for value in part.extents.tolist()] or [0.0]) < min_extent_mm:
            continue
        index = len(parts) + 1
        part_name = f"part_{index}"
        glb_path = os.path.join(out_dir, f"{part_name}.glb")
        stl_path = os.path.join(out_dir, f"{part_name}.stl")
        try:
            part.export(glb_path)
            part.export(stl_path)
        except Exception as exc:
            print(f"[parts] body {index} export failed: {exc}", flush=True)
            continue
        extents = [round(float(value), 2) for value in part.extents.tolist()]
        try:
            volume = round(float(abs(part.volume)), 2)
        except Exception:
            volume = 0.0
        parts.append({
            "index": index,
            "name": "主体" if index == 1 else f"零件 {index}",
            "glb_url": f"/api/data/{sid}/parts/{part_name}.glb",
            "stl_url": f"/api/data/{sid}/parts/{part_name}.stl",
            "faces": int(len(part.faces)),
            "extents_mm": extents,
            "volume_mm3": volume,
        })

    payload = {
        "sessionId": sid,
        "count": len(parts),
        "source": "connected-components",
        "parts": parts,
    }
    with open(manifest_path, "w", encoding="utf-8") as handle:
        json.dump(payload, handle, ensure_ascii=False, indent=2)
    return payload


@router.get("/api/printability/{sid}")
def printability(sid: str, relief: bool = False):
    """Run a lightweight local preflight before sending a model to print."""
    stl_path = os.path.join(session_dir(sid), "model_relief" if relief else "model", "mesh.stl")
    if not os.path.isfile(stl_path):
        raise HTTPException(404, "printable STL is not ready")
    try:
        import trimesh
        mesh = trimesh.load(stl_path, force="mesh")
        extents = [round(float(value), 2) for value in mesh.extents.tolist()]
        checks = {
            "watertight": bool(mesh.is_watertight),
            "volume": bool(mesh.is_volume and float(mesh.volume) > 0),
            "has_faces": bool(len(mesh.faces) > 0),
            "size_ok": bool(max(extents or [0]) <= 300 and min([v for v in extents if v > 0] or [0]) >= 1),
        }
        warnings = []
        if not checks["watertight"]: warnings.append("网格存在开口，建议重新生成或修复")
        if not checks["volume"]: warnings.append("模型体积无效，暂不建议打印")
        if not checks["size_ok"]: warnings.append("模型尺寸超出常用桌面打印范围")
        return {
            "sid": sid,
            "ready": all(checks.values()),
            "checks": checks,
            "warnings": warnings,
            "faces": int(len(mesh.faces)),
            "extents_mm": extents,
        }
    except Exception as exc:
        raise HTTPException(500, f"printability check failed: {exc}")


@router.get("/api/export/{sid}/{fmt}")
def export_model(sid: str, fmt: str, download: bool = False):
    """Serve the latest mesh in the requested format (stl|obj|glb)."""
    fmt = fmt.lower()
    if fmt not in ("stl", "obj", "glb"):
        raise HTTPException(400, "fmt must be stl|obj|glb")
    sd = session_dir(sid)
    candidate = os.path.join(sd, "model", f"mesh.{fmt}")
    if not os.path.isfile(candidate):
        raise HTTPException(404, f"mesh.{fmt} not generated yet")
    # Inline is important for GLB preview links; callers that need a download
    # can opt into an attachment with ?download=1.
    disposition = "attachment" if download else "inline"
    return FileResponse(
        candidate,
        filename=f"宜小智模型-{sid}.{fmt}",
        media_type=EXT_MIME.get("." + fmt, "application/octet-stream"),
        content_disposition_type=disposition,
    )


@router.get("/api/session/{sid}/result")
def session_result(sid: str):
    """Return the final preview/3D-model artifacts for a session, if ready."""
    sd = session_dir(sid)
    if not os.path.isdir(sd):
        raise HTTPException(404, "no such session")
    log = os.path.join(sd, "_progress.log")
    latest_step = None
    # Fast path: if previews/ already has files, treat as ready even if
    # the progress-log async writer hasn't caught up yet.
    pdir = os.path.join(sd, "previews")
    has_previews = os.path.isdir(pdir) and any(
        f.startswith("img_") and f.endswith(".png") for f in os.listdir(pdir)
    )
    if has_previews:
        latest_step = "done"
    if os.path.isfile(log):
        # peek last line
        try:
            with open(log, "rb") as f:
                f.seek(0, 2)
                size = f.tell()
                tail = b""
                while size > 0 and tail.count(b"\n") < 2:
                    size -= 1
                    f.seek(size)
                    tail = f.read(4096)
                last = tail.splitlines()[-1].decode("utf-8", "ignore")
                latest_step = json.loads(last).get("step")
        except Exception:
            pass
    if latest_step != "done":
        raise HTTPException(202, "still processing")
    result = {"session_id": sid, "ready": True}
    pdir = os.path.join(sd, "previews")
    if os.path.isdir(pdir):
        items = []
        for fname in sorted(os.listdir(pdir)):
            if not fname.endswith(".png"):
                continue
            with open(os.path.join(pdir, fname), "rb") as f:
                blob = f.read()
            import base64 as _b64
            items.append({
                "index": int(fname.split("_")[1].split(".")[0]),
                "b64": _b64.b64encode(blob).decode(),
                "path": f"/api/data/{sid}/previews/{fname}",
            })
        result["previews"] = items
    # Optional specs/thinking if available
    specs_path = os.path.join(sd, "specs.json")
    if os.path.isfile(specs_path):
        with open(specs_path, "r", encoding="utf-8") as f:
            result["specs"] = json.load(f)
    prompt_path = os.path.join(sd, "prompt.txt")
    if os.path.isfile(prompt_path):
        with open(prompt_path, "r", encoding="utf-8") as f:
            txt = f.read()
        # Extract thinking section if present
        parts = txt.split("\n\n--- thinking ---\n", 1)
        result["prompt"] = parts[0]
        if len(parts) > 1:
            result["thinking"] = parts[1].split("\n")
    return result
