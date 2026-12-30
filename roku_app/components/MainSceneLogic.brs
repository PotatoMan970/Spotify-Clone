' Pure helpers for the Musify Roku app. MainScene.xml includes this script.
' These functions do not touch SceneGraph nodes, so tests can run them in brs.

function SafeString(value as Dynamic) as String
    if value = invalid then return ""
    t = type(value)
    if t = "String" then return value
    if t = "Integer" or t = "LongInteger" or t = "Float" or t = "Double" then return Str(value).Trim()
    if t = "Boolean" then
        if value then return "true"
        return "false"
    end if
    return ""
end function

function SafeFloat(value as Dynamic)
    if value = invalid then return 0.0
    t = type(value)
    if t = "Integer" or t = "LongInteger" or t = "Float" or t = "Double" then return value
    if t = "String" then
        if value.Trim() = "" then return 0.0
        return Val(value)
    end if
    return 0.0
end function

function SafeInt(value as Dynamic) as Integer
    if value = invalid then return 0
    t = type(value)
    if t = "Integer" or t = "LongInteger" then return value
    return Int(SafeFloat(value))
end function

function TrimText(value as Dynamic) as String
    if value = invalid then return ""
    if type(value) = "String" then return value.Trim()
    return SafeString(value).Trim()
end function

function JoinStrings(items as Object, separator as String) as String
    out = ""
    if type(items) <> "roArray" then return out
    for i = 0 to items.Count() - 1
        if i > 0 then out = out + separator
        out = out + SafeString(items[i])
    end for
    return out
end function

function JsonQuote(text as String) as String
    out = Chr(34)
    for i = 1 to Len(text)
        ch = Mid(text, i, 1)
        code = Asc(ch)
        if code = 34 then
            out = out + Chr(92) + Chr(34)
        else if code = 92 then
            out = out + Chr(92) + Chr(92)
        else if code = 10 then
            out = out + Chr(92) + "n"
        else if code = 13 then
            out = out + Chr(92) + "r"
        else if code = 9 then
            out = out + Chr(92) + "t"
        else if code < 32 then
            out = out + Chr(92) + "u" + Right("0000" + Str(code).Trim(), 4)
        else
            out = out + ch
        end if
    end for
    return out + Chr(34)
end function

function JsonEncode(value as Dynamic) as String
    if value = invalid then return "null"
    t = type(value)
    if t = "Boolean" then
        if value then return "true"
        return "false"
    end if
    if t = "Integer" or t = "LongInteger" or t = "Float" or t = "Double" then
        return Str(value).Trim()
    end if
    if t = "String" then return JsonQuote(value)
    if t = "roArray" then
        out = "["
        for i = 0 to value.Count() - 1
            if i > 0 then out = out + ","
            out = out + JsonEncode(value[i])
        end for
        return out + "]"
    end if
    if t = "roAssociativeArray" then
        out = "{"
        first = true
        for each key in value.Keys()
            if not first then out = out + ","
            first = false
            out = out + JsonQuote(SafeString(key)) + ":" + JsonEncode(value[key])
        end for
        return out + "}"
    end if
    return "null"
end function

function ParseJsonValue(text as Dynamic) as Dynamic
    if type(text) <> "String" then return invalid
    if text.Trim() = "" then return invalid
    return ParseJson(text)
end function

function HexByte(number as Integer) as String
    digits = "0123456789ABCDEF"
    value = number
    if value < 0 then value = 0
    if value > 255 then value = 255
    hi = Int(value / 16)
    lo = value - hi * 16
    return Mid(digits, hi + 1, 1) + Mid(digits, lo + 1, 1)
end function

function UrlEncode(text as String) as String
    out = ""
    for i = 1 to Len(text)
        ch = Mid(text, i, 1)
        code = Asc(ch)
        if (code >= 48 and code <= 57) or (code >= 65 and code <= 90) or (code >= 97 and code <= 122) or code = 45 or code = 95 or code = 46 or code = 126 then
            out = out + ch
        else if code < 128 then
            out = out + "%" + HexByte(code)
        else if code < 2048 then
            b1 = 192 + Int(code / 64)
            b2 = 128 + (code - Int(code / 64) * 64)
            out = out + "%" + HexByte(b1) + "%" + HexByte(b2)
        else if code < 65536 then
            b1 = 224 + Int(code / 4096)
            b2 = 128 + (Int(code / 64) - Int(code / 4096) * 64)
            b3 = 128 + (code - Int(code / 64) * 64)
            out = out + "%" + HexByte(b1) + "%" + HexByte(b2) + "%" + HexByte(b3)
        else
            b1 = 240 + Int(code / 262144)
            b2 = 128 + (Int(code / 4096) - Int(code / 262144) * 64)
            b3 = 128 + (Int(code / 64) - Int(code / 4096) * 64)
            b4 = 128 + (code - Int(code / 64) * 64)
            out = out + "%" + HexByte(b1) + "%" + HexByte(b2) + "%" + HexByte(b3) + "%" + HexByte(b4)
        end if
    end for
    return out
end function

function NormalizeServerUrl(raw as Dynamic) as String
    url = TrimText(raw)
    if url = "" then return ""
    while Len(url) > 0 and Mid(url, Len(url), 1) = "/"
        url = Left(url, Len(url) - 1)
    end while
    low = LCase(url)
    if Left(low, 7) <> "http://" and Left(low, 8) <> "https://" then
        url = "http://" + url
        low = LCase(url)
    end if
    return url
end function

function IsValidServerUrl(url as Dynamic) as Boolean
    text = TrimText(url)
    if Len(text) < 10 then return false
    low = LCase(text)
    start = 0
    if Left(low, 7) = "http://" then
        start = 8
    else if Left(low, 8) = "https://" then
        start = 9
    else
        return false
    end if
    if Instr(1, text, " ") > 0 then return false
    rest = Mid(text, start)
    if rest = "" then return false
    if Left(rest, 1) = "/" then return false
    return true
end function

function BuildApiUrl(base as String, path as String) as String
    root = base
    while Len(root) > 0 and Mid(root, Len(root), 1) = "/"
        root = Left(root, Len(root) - 1)
    end while
    if Len(path) > 0 and Left(path, 1) <> "/" then path = "/" + path
    return root + path
end function

function BuildSearchPath(query as String) as String
    return "/api/search?q=" + UrlEncode(query) + "&filter=songs"
end function

function BuildStreamPath(videoId as String) as String
    return "/api/stream/" + UrlEncode(videoId) + "?format=m4a"
end function

function FindCookieValue(text as String, name as String) as String
    if Len(text) = 0 then return ""
    hay = LCase(text)
    needle = LCase(name) + "="
    foundAt = Instr(1, hay, needle)
    while foundAt > 0
        ok = true
        if foundAt > 1 then
            prev = Mid(hay, foundAt - 1, 1)
            if prev <> " " and prev <> ";" and prev <> "," and prev <> Chr(10) and prev <> Chr(9) and prev <> Chr(13) and prev <> ":" then ok = false
        end if
        if ok then
            value = ""
            i = foundAt + Len(needle)
            while i <= Len(text)
                ch = Mid(text, i, 1)
                if ch = ";" or ch = "," or ch = " " or ch = Chr(10) or ch = Chr(13) or ch = Chr(9) or ch = Chr(34) then exit while
                value = value + ch
                i = i + 1
            end while
            if Len(value) > 0 then return value
        end if
        foundAt = Instr(foundAt + 1, hay, needle)
    end while
    return ""
end function

function ExtractSessionToken(headersText as String, cookieText as String) as String
    token = FindCookieValue(headersText, "musify_session")
    if token = "" then token = FindCookieValue(cookieText, "musify_session")
    return token
end function

function TrackFromValue(track as Dynamic) as Object
    info = {id: "", title: "Untitled", artist: "Unknown artist", album: "", thumbnail: "", duration: 0.0}
    if type(track) <> "roAssociativeArray" then return info
    id = SafeString(track.id)
    if id = "" then id = SafeString(track.videoId)
    info.id = id
    title = SafeString(track.title)
    if title <> "" then info.title = title
    artist = SafeString(track.artist)
    if artist = "" then
        artists = track.artists
        if type(artists) = "roArray" then
            names = []
            for each entry in artists
                if type(entry) = "roAssociativeArray" then
                    n = SafeString(entry.name)
                    if n <> "" then names.Push(n)
                else if type(entry) = "String" then
                    if entry <> "" then names.Push(entry)
                end if
            end for
            if names.Count() > 0 then artist = JoinStrings(names, ", ")
        end if
    end if
    if artist <> "" then info.artist = artist
    album = track.album
    if type(album) = "roAssociativeArray" then
        an = SafeString(album.name)
        if an = "" then an = SafeString(album.title)
        info.album = an
    end if
    thumb = SafeString(track.thumbnail)
    if thumb = "" then thumb = SafeString(track.thumbnailUrl)
    info.thumbnail = thumb
    info.duration = SafeFloat(track.duration)
    if info.duration < 0 then info.duration = 0
    return info
end function

function FirstLetter(text as String) as String
    clean = text.Trim()
    if clean = "" then return "M"
    return UCase(Left(clean, 1))
end function

function Ellipsize(text as String, maxChars as Integer) as String
    if Len(text) <= maxChars then return text
    if maxChars <= 3 then return Left(text, maxChars)
    return Left(text, maxChars - 3) + "..."
end function

function FormatTime(seconds as Dynamic) as String
    total = Int(SafeFloat(seconds))
    if total < 0 then total = 0
    hours = Int(total / 3600)
    mins = Int((total - hours * 3600) / 60)
    secs = total - hours * 3600 - mins * 60
    ss = Str(secs).Trim()
    if Len(ss) < 2 then ss = "0" + ss
    if hours > 0 then
        mm = Str(mins).Trim()
        if Len(mm) < 2 then mm = "0" + mm
        return Str(hours).Trim() + ":" + mm + ":" + ss
    end if
    return Str(mins).Trim() + ":" + ss
end function

function Plural(count as Dynamic, word as String) as String
    n = SafeInt(count)
    if n = 1 then return Str(n).Trim() + " " + word
    return Str(n).Trim() + " " + word + "s"
end function

function DefaultLibrary() as Object
    return {liked: [], disliked: [], playlists: [], savedAlbums: [], savedArtists: [], recent: [], recentSearches: []}
end function

function DefaultHome() as Object
    return {recent: [], playlists: [], shelves: [], savedAlbums: [], savedArtists: [], likedCount: 0}
end function

function MakeDislikedMap(library as Dynamic) as Object
    map = {}
    if type(library) <> "roAssociativeArray" then return map
    disliked = library.disliked
    if type(disliked) <> "roArray" then return map
    for each item in disliked
        if type(item) = "roAssociativeArray" then
            id = SafeString(item.id)
            if id = "" then id = SafeString(item.videoId)
            if id <> "" then map[id] = true
        end if
    end for
    return map
end function

function IsDislikedId(disliked as Object, id as String) as Boolean
    if id = "" or type(disliked) <> "roAssociativeArray" then return false
    return disliked.DoesExist(id)
end function

function FindLocalPlaylist(library as Dynamic, id as String) as Dynamic
    if type(library) <> "roAssociativeArray" then return invalid
    playlists = library.playlists
    if type(playlists) <> "roArray" then return invalid
    for each playlist in playlists
        if type(playlist) = "roAssociativeArray" then
            if SafeString(playlist.id) = id then return playlist
        end if
    end for
    return invalid
end function

function BuildPlayableQueue(tracks as Dynamic, disliked as Object, startIndex as Integer) as Object
    out = {tracks: [], start: 0, blocked: false}
    if type(tracks) <> "roArray" then return out
    if tracks.Count() = 0 then return out
    if startIndex < 0 or startIndex >= tracks.Count() then startIndex = 0
    selectedId = TrackFromValue(tracks[startIndex]).id
    if selectedId <> "" and IsDislikedId(disliked, selectedId) then out.blocked = true
    for i = 0 to tracks.Count() - 1
        id = TrackFromValue(tracks[i]).id
        if id <> "" and not IsDislikedId(disliked, id) then
            if i = startIndex then out.start = out.tracks.Count()
            out.tracks.Push(tracks[i])
        end if
    end for
    return out
end function

function MakeOrder(count as Integer, shuffle as Boolean) as Object
    order = []
    if count < 0 then count = 0
    for i = 0 to count - 1
        order.Push(i)
    end for
    if shuffle and count > 1 then
        for i = count - 1 to 1 step -1
            span = i + 1
            j = Int(Rnd(1) * span)
            if j < 0 then j = 0
            if j > i then j = i
            tmp = order[i]
            order[i] = order[j]
            order[j] = tmp
        end for
    end if
    return order
end function

function FindOrderPosition(order as Dynamic, index as Integer) as Integer
    if type(order) <> "roArray" then return -1
    for i = 0 to order.Count() - 1
        if SafeInt(order[i]) = index then return i
    end for
    return -1
end function

function MakeOrderWithFirst(count as Integer, shuffle as Boolean, firstIndex as Integer) as Object
    order = MakeOrder(count, shuffle)
    if not shuffle then return order
    if firstIndex < 0 or firstIndex >= count then return order
    foundAt = FindOrderPosition(order, firstIndex)
    if foundAt <= 0 then return order
    out = [firstIndex]
    for i = 0 to order.Count() - 1
        if SafeInt(order[i]) <> firstIndex then out.Push(order[i])
    end for
    return out
end function

function NextIndexInOrder(current as Integer, order as Dynamic, wrap as Boolean) as Integer
    if type(order) <> "roArray" or order.Count() = 0 then return -1
    foundAt = FindOrderPosition(order, current)
    if foundAt < 0 then return SafeInt(order[0])
    foundAt = foundAt + 1
    if foundAt >= order.Count() then
        if wrap then return SafeInt(order[0])
        return -1
    end if
    return SafeInt(order[foundAt])
end function

function PrevIndexInOrder(current as Integer, order as Dynamic, wrap as Boolean) as Integer
    if type(order) <> "roArray" or order.Count() = 0 then return -1
    foundAt = FindOrderPosition(order, current)
    if foundAt < 0 then return -1
    foundAt = foundAt - 1
    if foundAt < 0 then
        if wrap then return SafeInt(order[order.Count() - 1])
        return -1
    end if
    return SafeInt(order[foundAt])
end function

function StateSnapshot(queue as Dynamic, index as Integer, order as Dynamic, shuffle as Boolean, repeatMode as String, source as Dynamic, position as Dynamic, volume as Double) as Object
    tracks = []
    if type(queue) = "roArray" then tracks = queue
    orderOut = []
    if type(order) = "roArray" then orderOut = order
    src = invalid
    if type(source) = "roAssociativeArray" then src = source
    return {tracks: tracks, index: index, order: orderOut, shuffle: shuffle, repeat: repeatMode, source: src, position: position, volume: volume}
end function

function NormalizePlayerState(raw as Dynamic) as Object
    out = {tracks: [], index: -1, order: [], shuffle: false, repeat: "off", source: invalid, position: 0.0, volume: 0.8}
    if type(raw) <> "roAssociativeArray" then
        return out
    end if
    tracks = []
    if type(raw.tracks) = "roArray" then tracks = raw.tracks
    out.tracks = tracks
    out.shuffle = (raw.shuffle = true)
    rep = SafeString(raw.repeat)
    if rep = "all" or rep = "one" or rep = "off" then out.repeat = rep
    if type(raw.source) = "roAssociativeArray" then out.source = raw.source
    out.position = SafeFloat(raw.position)
    if out.position < 0 then out.position = 0
    if raw.volume <> invalid then
        v = SafeFloat(raw.volume)
        if v >= 0 and v <= 1 then out.volume = v
    end if
    count = tracks.Count()
    idx = SafeInt(raw.index)
    if idx < 0 or idx >= count then idx = -1
    out.index = idx
    cleanOrder = []
    if type(raw.order) = "roArray" then
        for each value in raw.order
            n = SafeInt(value)
            if n >= 0 and n < count then cleanOrder.Push(n)
        end for
    end if
    if cleanOrder.Count() <> count then
        out.order = MakeOrder(count, out.shuffle)
    else
        out.order = cleanOrder
    end if
    if out.shuffle and out.index >= 0 and out.order.Count() > 0 then
        if FindOrderPosition(out.order, out.index) < 0 then out.order = MakeOrder(count, out.shuffle)
    end if
    return out
end function
