#!/usr/bin/env python3
"""Validates the Roku project structure before packaging."""
import os
import re
import sys
import xml.etree.ElementTree as ET

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
errors = []
notes = []


def fail(message):
    errors.append(message)


def read(rel):
    with open(os.path.join(ROOT, rel), "r", encoding="utf-8") as handle:
        return handle.read()


def check_manifest():
    path = os.path.join(ROOT, "manifest")
    if not os.path.isfile(path):
        fail("manifest is missing")
        return
    raw = open(path, "rb").read()
    if raw.startswith(b"\xef\xbb\xbf"):
        fail("manifest has a UTF-8 BOM")
    values = {}
    for number, line in enumerate(raw.decode("utf-8").splitlines(), 1):
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        if "=" not in line:
            fail("manifest line %d is not key=value: %r" % (number, line))
            continue
        key, value = line.split("=", 1)
        values[key.strip()] = value.strip()
    for key in ("title", "major_version", "minor_version", "build_version"):
        if not values.get(key):
            fail("manifest is missing %s" % key)
    for key in ("major_version", "minor_version", "build_version"):
        if values.get(key) and not values[key].isdigit():
            fail("manifest %s is not a number: %r" % (key, values[key]))
    if values.get("ui_resolutions") not in ("hd", "fhd", "sd"):
        fail("manifest ui_resolutions must be hd, fhd, or sd")
    notes.append("manifest: title=%s version=%s.%s.%s ui_resolutions=%s" % (
        values.get("title"), values.get("major_version"), values.get("minor_version"),
        values.get("build_version"), values.get("ui_resolutions")))


def check_files():
    required = [
        "manifest", "source/main.brs", "components/MainScene.xml", "components/MainScene.brs",
        "components/MainSceneLogic.brs", "components/MediaItem.xml", "components/MediaItem.brs",
        "components/ApiTask.xml", "components/ApiTask.brs", "images/icon.png",
        "README.md", "package.sh", "tests/logic_test.brs", "tests/run_logic_tests.sh",
        "tests/validate.py", "tests/backend_roku_test.py", "tests/contract_test.py",
    ]
    for rel in required:
        if not os.path.isfile(os.path.join(ROOT, rel)):
            fail("missing required file: " + rel)
    icon = os.path.join(ROOT, "images/icon.png")
    if os.path.isfile(icon) and os.path.getsize(icon) == 0:
        fail("images/icon.png is empty")
    notes.append("runtime files present")


def check_xml():
    components_dir = os.path.join(ROOT, "components")
    names = {}
    for filename in sorted(os.listdir(components_dir)):
        if not filename.endswith(".xml"):
            continue
        rel = "components/" + filename
        try:
            tree = ET.parse(os.path.join(ROOT, rel))
        except ET.ParseError as exc:
            fail("%s is not valid XML: %s" % (rel, exc))
            continue
        root = tree.getroot()
        if root.tag != "component":
            fail("%s root element is not <component>" % rel)
            continue
        name = root.attrib.get("name")
        extends = root.attrib.get("extends")
        if not name or not extends:
            fail("%s needs name and extends attributes" % rel)
            continue
        expected = filename[:-4]
        if name != expected:
            fail("%s component name %r does not match file name" % (rel, name))
        names[name] = (rel, root)
        scripts = root.findall("script")
        if not scripts:
            fail("%s has no script element" % rel)
        for script in scripts:
            uri = script.attrib.get("uri", "")
            if uri.startswith("pkg:/"):
                target = uri[5:]
                if not os.path.isfile(os.path.join(ROOT, target)):
                    fail("%s script uri does not exist: %s" % (rel, uri))
        ids = []
        for node in root.iter():
            if "id" in node.attrib:
                ids.append(node.attrib["id"])
        dupes = sorted(set(i for i in ids if ids.count(i) > 1))
        if dupes:
            fail("%s has duplicate node ids: %s" % (rel, ", ".join(dupes)))
        for node in root.iter("Poster"):
            uri = node.attrib.get("uri", "")
            if uri.startswith("pkg:/") and not os.path.isfile(os.path.join(ROOT, uri[5:])):
                fail("%s poster uri does not exist: %s" % (rel, uri))
        brs_rel = rel[:-4] + ".brs"
        if os.path.isfile(os.path.join(ROOT, brs_rel)):
            code = read(brs_rel)
            for found in re.findall(r'findNode\("([^"]+)"\)', code):
                if found not in ids:
                    fail("%s findNode(%r) has no node in %s" % (brs_rel, found, rel))
    for needed in ("MainScene", "MediaItem", "ApiTask"):
        if needed not in names:
            fail("component %s is missing" % needed)
    if "MainScene" in names:
        root = names["MainScene"][1]
        ids = set(n.attrib["id"] for n in root.iter() if "id" in n.attrib)
        needed_ids = [
            "bg", "headerLogo", "brandLabel", "accountLabel", "screenTitle", "screenSubtitle",
            "messageLabel", "contentList", "loadingLabel", "toastBg", "toastLabel", "miniBar",
            "miniArt", "miniTitle", "miniArtist", "miniState", "nowPlaying", "npHeading",
            "npAccount", "npArtFallback", "npArtInitial", "npArt", "npTitle", "npArtist",
            "npAlbum", "npState", "npProgressBg", "npProgressFill", "npTimeCur", "npTimeTotal",
            "npControls", "audio", "tickTimer",
        ]
        for node_id in needed_ids:
            if node_id not in ids:
                fail("MainScene.xml is missing node id: " + node_id)
        for row_id in ("contentList", "npControls"):
            node = next((n for n in root.iter() if n.attrib.get("id") == row_id), None)
            if node is None or node.tag != "RowList":
                fail("%s must be a RowList" % row_id)
            elif node.attrib.get("itemComponentName") != "MediaItem":
                fail("%s must use itemComponentName=MediaItem" % row_id)
        if not any(n.tag == "Audio" and n.attrib.get("id") == "audio" for n in root.iter()):
            fail("MainScene.xml needs an Audio node with id audio")
        if not any(n.tag == "Timer" and n.attrib.get("id") == "tickTimer" for n in root.iter()):
            fail("MainScene.xml needs a Timer node with id tickTimer")
    if "MediaItem" in names:
        interface = names["MediaItem"][1].find("interface")
        fields = set(f.attrib.get("id") for f in interface.findall("field")) if interface is not None else set()
        for field in ("itemContent", "focusPercent", "itemHasFocus", "width", "height"):
            if field not in fields:
                fail("MediaItem interface is missing field: " + field)
    if "ApiTask" in names:
        interface = names["ApiTask"][1].find("interface")
        fields = set(f.attrib.get("id") for f in interface.findall("field")) if interface is not None else set()
        for field in ("tag", "method", "url", "body", "sessionToken", "timeoutSeconds",
                      "statusCode", "responseText", "responseHeaders", "errorMessage", "done"):
            if field not in fields:
                fail("ApiTask interface is missing field: " + field)
    notes.append("XML components valid: " + ", ".join(sorted(names)))


def check_brightscript():
    main = read("source/main.brs")
    if 'CreateScene("MainScene")' not in main or "roSGScreen" not in main:
        fail("source/main.brs must create the MainScene with roSGScreen.CreateScene")
    if "sub Main" not in main and "function Main" not in main:
        fail("source/main.brs needs a Main entry point")
    if "IsScreenClosed" not in main:
        fail("source/main.brs must wait for the screen to close")
    code = read("components/MainScene.brs")
    logic = read("components/MainSceneLogic.brs")
    task = read("components/ApiTask.brs")
    item = read("components/MediaItem.brs")
    combined = code + "\n" + logic + "\n" + task + "\n" + item
    for required in (
        "Init", "onKeyEvent", "ShowConnect", "ShowLogin", "ShowHome", "ShowSearch", "ShowLibrary",
        "ShowSettings", "ShowQueue", "ShowNowPlaying", "ShowDetail", "PlayQueue", "StartTrack",
        "PlaybackPlay", "PlaybackPause", "TogglePlayPause", "NextTrack", "PreviousTrack",
        "SeekBy", "ToggleShuffle", "CycleRepeat", "HandleTrackFinished", "PersistState", "OnTick",
    ):
        if not re.search(r"(?m)^(sub|function)\s+%s\s*\(" % re.escape(required), code):
            fail("MainScene.brs is missing function: " + required)
    if "roUrlTransfer" not in task:
        fail("ApiTask.brs must use roUrlTransfer")
    if "AsyncGetToString" not in task or "AsyncPostFromString" not in task:
        fail("ApiTask.brs must use async roUrlTransfer methods")
    if "X-Musify-Session" not in task:
        fail("ApiTask.brs must send X-Musify-Session")
    if "GetFailureReason" not in task or "AsyncCancel" not in task:
        fail("ApiTask.brs needs failure and timeout handling")
    for api in (
        "/api/health", "/api/auth/login", "/api/auth/session", "/api/auth/logout",
        "/api/home", "/api/library", "/api/state", "/api/search?q=", "/api/album/",
        "/api/artist/", "/api/yt/playlist/", "/api/library/recent", "musify_session",
    ):
        if api not in code and api not in logic:
            fail("Roku code does not reference required API path: " + api)
    for feature in ('streamFormat = "mp4"', '?format=m4a', "BuildStreamPath"):
        if feature not in code and feature not in logic:
            fail("Roku playback code is missing: " + feature)
    if re.search(r"https?://[^\"'\s]*(?:youtube\.com|youtu\.be|googlevideo)", combined):
        fail("Roku code must not contain YouTube CDN URLs")
    if re.search(r"(?m)^\s*print\b", code + "\n" + task + "\n" + item + "\n" + logic, re.I):
        fail("Runtime code should not print logs (credentials/tokens must never be logged)")
    for bad in ("roHtmlWidget", "WebView", "javascript:"):
        if bad.lower() in combined.lower():
            fail("Roku app must be native, found: " + bad)
    for secret_word in ("password", "sessionToken", "token"):
        for match in re.finditer(r"(?m)^\s*print\b.*$", combined, re.I):
            if secret_word.lower() in match.group(0).lower():
                fail("Logging statement appears to print " + secret_word)
    if "dlg.secureMode = true" not in code and "secureMode = true" not in code:
        fail("Password keyboard dialog should use secureMode")
    if "IsDislikedId" not in logic or "BuildPlayableQueue" not in logic:
        fail("Dislike-aware queue logic is missing")
    notes.append("BrightScript structure and API references present")


def main():
    check_manifest()
    check_files()
    if not errors:
        check_xml()
        check_brightscript()
    if errors:
        print("VALIDATION FAILED:")
        for error in errors:
            print("  - " + error)
        return 1
    for note in notes:
        print("  OK:", note)
    print("VALIDATION PASSED")
    return 0


if __name__ == "__main__":
    sys.exit(main())
