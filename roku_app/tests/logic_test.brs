' Tests for the pure Roku helper functions. Run with tests/run_logic_tests.sh.

function AnyToString(value as Dynamic) as String
    if value = invalid then return "invalid"
    if type(value) = "String" then return value
    if type(value) = "Boolean" then
        if value then return "true"
        return "false"
    end if
    if type(value) = "roArray" or type(value) = "roAssociativeArray" then return JsonEncode(value)
    return SafeString(value)
end function

function Check(name as String, actual as Dynamic, expected as Dynamic) as Integer
    if actual <> expected then
        print "FAIL " + name + " | expected=" + AnyToString(expected) + " | actual=" + AnyToString(actual)
        return 1
    end if
    print "PASS " + name
    return 0
end function

sub Main()
    fails = 0

    fails = fails + Check("normalize with spaces and slashes", NormalizeServerUrl("  http://192.168.1.100:8123///  "), "http://192.168.1.100:8123")
    fails = fails + Check("normalize adds http", NormalizeServerUrl("192.168.1.5:8123"), "http://192.168.1.5:8123")
    fails = fails + Check("normalize keeps https", NormalizeServerUrl("https://music.local/"), "https://music.local")
    fails = fails + Check("valid url", IsValidServerUrl("http://192.168.1.100:8123"), true)
    fails = fails + Check("valid https url", IsValidServerUrl("https://music.example"), true)
    fails = fails + Check("invalid url without host", IsValidServerUrl("http://"), false)
    fails = fails + Check("invalid url scheme", IsValidServerUrl("ftp://192.168.1.2"), false)
    fails = fails + Check("invalid url with space", IsValidServerUrl("http://my server:8123"), false)

    fails = fails + Check("url encode query", UrlEncode("hello world&x=1"), "hello%20world%26x%3D1")
    fails = fails + Check("url encode safe chars", UrlEncode("abc_123-XYZ.ok~"), "abc_123-XYZ.ok~")
    fails = fails + Check("search path", BuildSearchPath("hello world"), "/api/search?q=hello%20world&filter=songs")
    fails = fails + Check("stream path", BuildStreamPath("abc_123-XYZ"), "/api/stream/abc_123-XYZ?format=m4a")
    fails = fails + Check("api url", BuildApiUrl("http://x:8123/", "/api/health"), "http://x:8123/api/health")

    header = "content-type: application/json" + Chr(10) + "set-cookie: musify_session=tok123.abc-4; Path=/; HttpOnly; SameSite=Lax" + Chr(10)
    fails = fails + Check("session token from set-cookie", ExtractSessionToken(header, ""), "tok123.abc-4")
    fails = fails + Check("session token from cookie text", ExtractSessionToken("", "other=1; musify_session=fallback9; Path=/"), "fallback9")
    fails = fails + Check("session token missing", ExtractSessionToken("content-type: text/plain", ""), "")

    obj = {name: "A " + Chr(34) + "quoted" + Chr(34) + " name", count: 3, ok: true, list: [1, "x"], none: invalid}
    encoded = JsonEncode(obj)
    parsed = ParseJsonValue(encoded)
    fails = fails + Check("json type", type(parsed), "roAssociativeArray")
    fails = fails + Check("json name", parsed.name, "A " + Chr(34) + "quoted" + Chr(34) + " name")
    fails = fails + Check("json count", parsed.count, 3)
    fails = fails + Check("json bool", parsed.ok, true)
    fails = fails + Check("json list", JsonEncode(parsed.list), "[1," + Chr(34) + "x" + Chr(34) + "]")
    fails = fails + Check("json null", parsed.none, invalid)
    fails = fails + Check("json invalid text", ParseJsonValue("{oops"), invalid)

    fails = fails + Check("format time zero", FormatTime(0), "0:00")
    fails = fails + Check("format time 65", FormatTime(65), "1:05")
    fails = fails + Check("format time hour", FormatTime(3661), "1:01:01")
    fails = fails + Check("plural one", Plural(1, "song"), "1 song")
    fails = fails + Check("plural many", Plural(3, "song"), "3 songs")
    fails = fails + Check("ellipsize short", Ellipsize("Hello", 10), "Hello")
    fails = fails + Check("ellipsize long", Ellipsize("Hello world", 8), "Hello...")

    track = {id: "vid1", title: "Song One", artists: [{name: "Artist A"}, {name: "Artist B"}], album: {name: "Record"}, thumbnail: "https://img/1.jpg", duration: 215}
    info = TrackFromValue(track)
    fails = fails + Check("track id", info.id, "vid1")
    fails = fails + Check("track artist join", info.artist, "Artist A, Artist B")
    fails = fails + Check("track album", info.album, "Record")
    fails = fails + Check("track thumbnail", info.thumbnail, "https://img/1.jpg")
    fails = fails + Check("track duration", info.duration, 215)
    emptyInfo = TrackFromValue(invalid)
    fails = fails + Check("empty track title", emptyInfo.title, "Untitled")

    library = {liked: [{id: "a"}, {id: "b"}], disliked: [{id: "b"}, {id: "c"}], playlists: [{id: "disliked-songs", title: "Disliked Songs"}, {id: "p1", title: "My List"}], recentSearches: []}
    disliked = MakeDislikedMap(library)
    fails = fails + Check("disliked count", disliked.Count(), 2)
    fails = fails + Check("disliked has c", IsDislikedId(disliked, "c"), true)
    fails = fails + Check("disliked not a", IsDislikedId(disliked, "a"), false)
    tracks = [{id: "a", title: "A"}, {id: "b", title: "B"}, {id: "c", title: "C"}]
    playable = BuildPlayableQueue(tracks, disliked, 0)
    fails = fails + Check("playable filters disliked", playable.tracks.Count(), 1)
    fails = fails + Check("playable start at selected", playable.start, 0)
    fails = fails + Check("playable not blocked", playable.blocked, false)
    blocked = BuildPlayableQueue(tracks, disliked, 1)
    fails = fails + Check("playable blocks disliked selection", blocked.blocked, true)
    playlist = FindLocalPlaylist(library, "p1")
    fails = fails + Check("find playlist", playlist.title, "My List")
    fails = fails + Check("missing playlist", FindLocalPlaylist(library, "none"), invalid)

    fails = fails + Check("order sequential", JsonEncode(MakeOrder(4, false)), "[0,1,2,3]")
    shuffled = MakeOrder(6, true)
    fails = fails + Check("order count", shuffled.Count(), 6)
    seen = {}
    for each v in shuffled
        seen[SafeString(v)] = true
    end for
    fails = fails + Check("order is permutation", seen.Count(), 6)
    withFirst = MakeOrderWithFirst(6, true, 4)
    fails = fails + Check("order first item", withFirst[0], 4)
    fails = fails + Check("order with first count", withFirst.Count(), 6)
    seqWithFirst = MakeOrderWithFirst(6, false, 4)
    fails = fails + Check("sequential ignores first", JsonEncode(seqWithFirst), "[0,1,2,3,4,5]")

    fails = fails + Check("next item", NextIndexInOrder(0, [0, 1, 2], false), 1)
    fails = fails + Check("next wraps", NextIndexInOrder(2, [0, 1, 2], true), 0)
    fails = fails + Check("next at end", NextIndexInOrder(2, [0, 1, 2], false), -1)
    fails = fails + Check("prev item", PrevIndexInOrder(2, [0, 1, 2], false), 1)
    fails = fails + Check("prev wraps", PrevIndexInOrder(0, [0, 1, 2], true), 2)
    fails = fails + Check("prev at start", PrevIndexInOrder(0, [0, 1, 2], false), -1)
    fails = fails + Check("next shuffled order", NextIndexInOrder(1, [3, 1, 0, 2], false), 0)

    restored = NormalizePlayerState({tracks: [{id: "a", title: "A"}, {id: "b", title: "B"}], index: 1, order: [1, 0], shuffle: true, repeat: "all", source: {type: "album", id: "al", title: "Album"}, position: 12.5, volume: 0.4})
    fails = fails + Check("restore tracks", restored.tracks.Count(), 2)
    fails = fails + Check("restore index", restored.index, 1)
    fails = fails + Check("restore order", JsonEncode(restored.order), "[1,0]")
    fails = fails + Check("restore shuffle", restored.shuffle, true)
    fails = fails + Check("restore repeat", restored.repeat, "all")
    fails = fails + Check("restore source", restored.source.id, "al")
    fails = fails + Check("restore position", restored.position, 12.5)
    fails = fails + Check("restore volume", restored.volume, 0.4)
    defaulted = NormalizePlayerState(invalid)
    fails = fails + Check("default index", defaulted.index, -1)
    fails = fails + Check("default repeat", defaulted.repeat, "off")
    fails = fails + Check("default volume", defaulted.volume, 0.8)
    badIndex = NormalizePlayerState({tracks: [{id: "a"}], index: 9, order: [], shuffle: false})
    fails = fails + Check("bad index cleared", badIndex.index, -1)
    fails = fails + Check("order rebuilt", JsonEncode(badIndex.order), "[0]")

    snap = StateSnapshot(tracks, 2, [2, 0, 1], false, "off", {type: "liked", id: "liked", title: "Liked Songs"}, 33.0, 0.8)
    snapText = JsonEncode(snap)
    snapBack = ParseJsonValue(snapText)
    fails = fails + Check("snapshot tracks", snapBack.tracks.Count(), 3)
    fails = fails + Check("snapshot index", snapBack.index, 2)
    fails = fails + Check("snapshot repeat", snapBack.repeat, "off")
    fails = fails + Check("snapshot source type", snapBack.source.type, "liked")
    fails = fails + Check("snapshot position", snapBack.position, 33)

    print "FAILURES=" + Str(fails).Trim()
end sub
