' MainScene: screens, remote navigation, API calls, account state, queue and audio.

sub Init()
    m.registry = CreateObject("roRegistrySection", "Musify")
    m.bg = m.top.findNode("bg")
    m.headerLogo = m.top.findNode("headerLogo")
    m.brandLabel = m.top.findNode("brandLabel")
    m.accountLabel = m.top.findNode("accountLabel")
    m.screenTitle = m.top.findNode("screenTitle")
    m.screenSubtitle = m.top.findNode("screenSubtitle")
    m.messageLabel = m.top.findNode("messageLabel")
    m.contentList = m.top.findNode("contentList")
    m.loadingLabel = m.top.findNode("loadingLabel")
    m.toastBg = m.top.findNode("toastBg")
    m.toastLabel = m.top.findNode("toastLabel")
    m.miniBar = m.top.findNode("miniBar")
    m.miniArt = m.top.findNode("miniArt")
    m.miniTitle = m.top.findNode("miniTitle")
    m.miniArtist = m.top.findNode("miniArtist")
    m.miniState = m.top.findNode("miniState")
    m.nowPlaying = m.top.findNode("nowPlaying")
    m.npHeading = m.top.findNode("npHeading")
    m.npAccount = m.top.findNode("npAccount")
    m.npArtFallback = m.top.findNode("npArtFallback")
    m.npArtInitial = m.top.findNode("npArtInitial")
    m.npArt = m.top.findNode("npArt")
    m.npTitle = m.top.findNode("npTitle")
    m.npArtist = m.top.findNode("npArtist")
    m.npAlbum = m.top.findNode("npAlbum")
    m.npState = m.top.findNode("npState")
    m.npProgressFill = m.top.findNode("npProgressFill")
    m.npTimeCur = m.top.findNode("npTimeCur")
    m.npTimeTotal = m.top.findNode("npTimeTotal")
    m.npControls = m.top.findNode("npControls")
    m.audio = m.top.findNode("audio")
    m.tickTimer = m.top.findNode("tickTimer")

    m.contentList.observeField("rowItemSelected", "OnContentSelected")
    m.contentList.observeField("rowItemFocused", "OnContentFocused")
    m.npControls.observeField("rowItemSelected", "OnControlSelected")
    m.audio.observeField("state", "OnAudioState")
    m.tickTimer.observeField("fire", "OnTick")

    m.screen = "boot"
    m.stack = []
    m.rows = []
    m.rowSpecs = []
    m.itemMap = {}
    m.keySeq = 0
    m.currentFocusRow = 0
    m.currentFocusCol = 0
    m.requests = {}
    m.reqSeq = 0
    m.keyboardDialog = invalid
    m.inputHandler = ""
    m.refocusTicks = 0
    m.toastTicks = 0

    m.serverUrl = ""
    m.token = ""
    m.account = invalid
    m.accountName = ""
    m.loginName = ""
    m.loginPassword = ""
    m.health = invalid
    m.healthPurpose = ""
    m.lastHealthError = ""
    m.settingsMessage = ""
    m.connectFocus = 0
    m.library = invalid
    m.dislikedIds = {}
    m.homeData = invalid
    m.homePendingFocus = invalid
    m.homeError = ""
    m.libraryDone = false
    m.stateDone = false
    m.libraryError = ""
    m.searchQuery = ""
    m.searchTracks = invalid
    m.searchError = ""
    m.detailKind = ""
    m.detailId = ""
    m.detailKey = ""
    m.detailCache = {}
    m.detailFocusRow = 0
    m.detailFocusCol = 0

    m.queue = []
    m.queueIndex = -1
    m.queueOrder = []
    m.shuffle = false
    m.repeatMode = "off"
    m.source = invalid
    m.loaded = false
    m.audioState = "none"
    m.audioError = ""
    m.position = 0.0
    m.pendingSeek = 0.0
    m.duration = 0.0
    m.savePending = false
    m.saveTicks = 0
    m.npFocus = 2

    SetupContentList()
    SetupNowPlayingControls()
    m.tickTimer.control = "start"
    m.top.setFocus(true)
    StartApp()
end sub

sub SetupContentList()
    m.contentList.drawFocusFeedback = false
    m.contentList.vertFocusAnimationStyle = "floatingFocus"
    m.contentList.rowFocusAnimationStyle = "floatingFocus"
    m.contentList.rowLabelColor = "0xC4CEDCFF"
    m.contentList.rowLabelFont = "font:MediumBoldSystemFont"
    m.contentList.rowLabelOffset = [[0, 8]]
    m.contentList.focusXOffset = [0]
    m.contentList.itemSpacing = [0, 14]
end sub

sub SetupNowPlayingControls()
    content = CreateObject("roSGNode", "ContentNode")
    row = CreateObject("roSGNode", "ContentNode")
    row.title = ""
    AddCtl(row, "Shuffle", "On / Off", "ctl:shuffle")
    AddCtl(row, "Previous", "Restart", "ctl:prev")
    AddCtl(row, "Play/Pause", "Toggle", "ctl:play")
    AddCtl(row, "Next", "Skip", "ctl:next")
    AddCtl(row, "Repeat", "Off / All / One", "ctl:repeat")
    AddCtl(row, "Queue", "Open", "ctl:queue")
    AddCtl(row, "Back", "Return", "ctl:back")
    content.appendChild(row)
    m.npControls.content = content
    m.npControls.numRows = 1
    m.npControls.rowHeights = [96]
    m.npControls.rowItemSize = [[116, 96]]
    m.npControls.rowItemSpacing = [[10, 0]]
    m.npControls.rowSpacings = [0]
    m.npControls.showRowLabel = [false]
    m.npControls.showRowCounter = [false]
    m.npControls.itemSpacing = [0, 0]
    m.npControls.jumpToRowItem = [0, 2]
end sub

sub FillItemFields(item as Object, fields as Object)
    own = {}
    extra = {}
    for each name in fields
        if item.hasField(name) then
            own[name] = fields[name]
        else
            extra[name] = fields[name]
        end if
    end for
    if own.Count() > 0 then item.setFields(own)
    if extra.Count() > 0 then item.addFields(extra)
end sub

sub AddCtl(row as Object, title as String, subtitle as String, key as String)
    item = CreateObject("roSGNode", "ContentNode")
    FillItemFields(item, {title: title, subtitle: subtitle, thumbnail: "", variant: "tile", itemKey: key})
    row.appendChild(item)
end sub

sub SaveSetting(key as String, value as String)
    m.registry.Write(key, value)
    m.registry.Flush()
end sub

sub DeleteSetting(key as String)
    m.registry.Delete(key)
    m.registry.Flush()
end sub

sub StartApp()
    m.serverUrl = NormalizeServerUrl(m.registry.Read("serverUrl"))
    m.token = m.registry.Read("sessionToken")
    m.accountName = m.registry.Read("accountName")
    m.loginName = m.accountName
    if not IsValidServerUrl(m.serverUrl) then
        m.serverUrl = ""
        ShowConnect("Enter your Musify server address to begin.")
        return
    end if
    if m.token <> "" then
        ShowBootLoading("Checking your session...")
        ValidateSession("startup")
    else
        RequestHealth("startup")
    end if
end sub

sub ShowBootLoading(text as String)
    m.screen = "boot"
    m.stack = []
    m.nowPlaying.visible = false
    m.contentList.visible = false
    m.headerLogo.visible = true
    m.brandLabel.visible = true
    m.accountLabel.visible = false
    m.screenTitle.visible = true
    m.screenTitle.text = "Musify"
    m.screenSubtitle.visible = false
    m.messageLabel.visible = false
    m.miniBar.visible = false
    m.loadingLabel.text = text
    m.loadingLabel.visible = true
end sub

sub ShowMainChrome()
    m.nowPlaying.visible = false
    m.contentList.visible = true
    m.headerLogo.visible = true
    m.brandLabel.visible = true
    m.accountLabel.visible = true
    m.screenTitle.visible = true
    m.screenSubtitle.visible = true
    m.miniBar.visible = false
    m.accountLabel.text = m.accountName
    UpdateMiniBar()
end sub

sub SetHeader(title as String, subtitle as String)
    m.screenTitle.text = title
    m.screenSubtitle.text = subtitle
    m.screenSubtitle.visible = (subtitle <> "")
end sub

sub SetMessage(text as String)
    m.messageLabel.text = text
    m.messageLabel.visible = (text <> "")
end sub

sub ShowToast(text as String)
    if text = "" then return
    m.toastLabel.text = Ellipsize(text, 100)
    m.toastLabel.visible = true
    m.toastBg.visible = true
    m.toastTicks = 7
end sub

function CurrentFocus() as Object
    if m.screen = "nowplaying" then return [0, m.npFocus]
    return [m.currentFocusRow, m.currentFocusCol]
end function

function FieldArray(source as Dynamic, field as String) as Object
    if type(source) = "roAssociativeArray" then
        value = source[field]
        if type(value) = "roArray" then return value
    end if
    return []
end function

function NewItemKey(prefix as String) as String
    m.keySeq = m.keySeq + 1
    return prefix + ":" + Str(m.keySeq).Trim()
end function

sub BeginRows()
    m.rows = []
    m.rowSpecs = []
    m.itemMap = {}
end sub

function NewRow(title as String, variant as String, label as Boolean, itemW as Integer, itemH as Integer, rowH as Integer) as Object
    row = CreateObject("roSGNode", "ContentNode")
    row.title = title
    m.rows.Push(row)
    m.rowSpecs.Push({label: label, w: itemW, h: itemH, rh: rowH, variant: variant})
    return row
end function

function AddCard(row as Object, title as String, subtitle as String, thumb as String, key as String) as Object
    item = CreateObject("roSGNode", "ContentNode")
    FillItemFields(item, {title: title, subtitle: subtitle, thumbnail: SafeString(thumb), variant: "card", itemKey: key})
    row.appendChild(item)
    return item
end function

function AddTile(row as Object, title as String, subtitle as String, key as String) as Object
    item = CreateObject("roSGNode", "ContentNode")
    FillItemFields(item, {title: title, subtitle: subtitle, thumbnail: "", variant: "tile", itemKey: key})
    row.appendChild(item)
    return item
end function

function FirstThumb(tracks as Dynamic) as String
    if type(tracks) <> "roArray" then return ""
    for each track in tracks
        info = TrackFromValue(track)
        if info.thumbnail <> "" then return info.thumbnail
    end for
    return ""
end function

function CollectionThumb(item as Dynamic) as String
    if type(item) <> "roAssociativeArray" then return ""
    thumb = SafeString(item.thumbnail)
    if thumb = "" then thumb = SafeString(item.thumbnailUrl)
    if thumb = "" then thumb = FirstThumb(item.tracks)
    return thumb
end function

function DetailTitle(data as Dynamic) as String
    if type(data) <> "roAssociativeArray" then return "Untitled"
    title = SafeString(data.title)
    if title = "" then title = SafeString(data.name)
    if title = "" then title = "Untitled"
    return title
end function

function ServerAddressText() as String
    if m.serverUrl = "" then return "Not set"
    return m.serverUrl
end function

function HealthSummary() as String
    if m.lastHealthError <> "" then return "Offline: " + m.lastHealthError
    if type(m.health) = "roAssociativeArray" then
        if m.health.ok = true then
            summary = SafeString(m.health.app)
            if summary = "" then summary = "Musify"
            version = SafeString(m.health.version)
            if version <> "" then summary = summary + " " + version
            catalogue = SafeString(m.health.catalogue)
            if catalogue <> "" then summary = summary + " · " + catalogue
            return summary
        end if
    end if
    return "Not checked yet"
end function

sub AddNavRow()
    row = NewRow("Browse", "tile", false, 188, 84, 92)
    AddTile(row, "Home", "Your music", "nav:home")
    AddTile(row, "Search", "Find songs", "nav:search")
    AddTile(row, "Library", "Playlists and more", "nav:library")
    npSub = "Nothing playing"
    if m.queueIndex >= 0 and m.queueIndex < m.queue.Count() then
        npSub = TrackFromValue(m.queue[m.queueIndex]).title
    end if
    AddTile(row, "Now Playing", npSub, "nav:nowplaying")
    AddTile(row, "Settings", "Server and account", "nav:settings")
end sub

sub AddTrackRow(title as String, tracks as Object, source as Object)
    row = NewRow(title, "card", true, 184, 232, 280)
    ctxKey = NewItemKey("row")
    m.itemMap[ctxKey] = {kind: "trackRow", tracks: tracks, source: source}
    for i = 0 to tracks.Count() - 1
        info = TrackFromValue(tracks[i])
        key = ctxKey + ":" + Str(i).Trim()
        m.itemMap[key] = {kind: "track", rowKey: ctxKey, index: i}
        subText = info.artist
        if info.album <> "" then subText = subText + " · " + info.album
        AddCard(row, info.title, subText, info.thumbnail, key)
    end for
end sub

sub AddAlbumRow(title as String, albums as Object)
    row = NewRow(title, "card", true, 184, 232, 280)
    for each album in albums
        if type(album) = "roAssociativeArray" then
            atitle = SafeString(album.title)
            if atitle = "" then atitle = SafeString(album.name)
            if atitle = "" then atitle = "Album"
            key = NewItemKey("album")
            m.itemMap[key] = {kind: "open", openKind: "album", id: SafeString(album.id), title: atitle}
            subText = "Album"
            artist = SafeString(album.artist)
            if artist <> "" then subText = subText + " · " + artist
            AddCard(row, atitle, subText, CollectionThumb(album), key)
        end if
    end for
end sub

sub AddArtistRow(title as String, artists as Object)
    row = NewRow(title, "card", true, 184, 232, 280)
    for each artist in artists
        if type(artist) = "roAssociativeArray" then
            aname = SafeString(artist.name)
            if aname = "" then aname = SafeString(artist.title)
            if aname = "" then aname = "Artist"
            key = NewItemKey("artist")
            m.itemMap[key] = {kind: "open", openKind: "artist", id: SafeString(artist.id), title: aname}
            AddCard(row, aname, "Artist", CollectionThumb(artist), key)
        end if
    end for
end sub

sub AddShelfRow(title as String, items as Object)
    row = NewRow(title, "card", true, 184, 232, 280)
    for each item in items
        if type(item) = "roAssociativeArray" then
            itype = SafeString(item.type)
            if itype = "" then itype = "playlist"
            if itype = "track" then
                info = TrackFromValue(item)
                key = NewItemKey("single")
                m.itemMap[key] = {kind: "singleTrack", track: item}
                AddCard(row, info.title, info.artist, info.thumbnail, key)
            else if itype = "liked" then
                key = NewItemKey("liked")
                m.itemMap[key] = {kind: "liked"}
                AddCard(row, "Liked Songs", "Playlist", "", key)
            else
                ctitle = SafeString(item.title)
                if ctitle = "" then ctitle = SafeString(item.name)
                if ctitle = "" then ctitle = "Untitled"
                key = NewItemKey("open")
                openKind = itype
                if openKind = "playlist" and item.local = true then openKind = "localPlaylist"
                m.itemMap[key] = {kind: "open", openKind: openKind, id: SafeString(item.id), title: ctitle}
                AddCard(row, ctitle, itype, CollectionThumb(item), key)
            end if
        end if
    end for
end sub

sub ApplyRows(focusRow as Integer, focusCol as Integer)
    content = CreateObject("roSGNode", "ContentNode")
    heights = []
    itemSizes = []
    itemSpaces = []
    rowSpaces = []
    showLabels = []
    showCounters = []
    count = m.rows.Count()
    for i = 0 to count - 1
        spec = m.rowSpecs[i]
        content.appendChild(m.rows[i])
        heights.Push(spec.rh)
        itemSizes.Push([spec.w, spec.h])
        itemSpaces.Push([18, 0])
        rowSpaces.Push(14)
        showLabels.Push(spec.label)
        showCounters.Push(false)
    end for
    m.contentList.content = content
    if count >= 2 then
        m.contentList.numRows = 2
    else if count = 1 then
        m.contentList.numRows = 1
    else
        m.contentList.numRows = 1
    end if
    m.contentList.rowHeights = heights
    m.contentList.rowItemSize = itemSizes
    m.contentList.rowItemSpacing = itemSpaces
    m.contentList.rowSpacings = rowSpaces
    m.contentList.showRowLabel = showLabels
    m.contentList.showRowCounter = showCounters
    m.contentList.visible = true
    m.contentList.setFocus(true)
    if count = 0 then return
    if focusRow < 0 or focusRow >= count then focusRow = 0
    itemCount = m.rows[focusRow].getChildCount()
    if itemCount <= 0 then
        focusCol = 0
    else if focusCol < 0 or focusCol >= itemCount then
        focusCol = 0
    end if
    m.currentFocusRow = focusRow
    m.currentFocusCol = focusCol
    m.contentList.jumpToRowItem = [focusRow, focusCol]
end sub

sub AddEmptyDetailRow(text as String)
    row = NewRow("Details", "tile", true, 560, 84, 132)
    key = NewItemKey("info")
    m.itemMap[key] = {kind: "info"}
    AddTile(row, text, "Press Back to return", key)
end sub

sub AddPlaylistRow(title as String, playlists as Object)
    row = NewRow(title, "card", true, 184, 232, 280)
    for each playlist in playlists
        if type(playlist) = "roAssociativeArray" then
            ptitle = SafeString(playlist.title)
            if ptitle = "" then ptitle = SafeString(playlist.name)
            if ptitle = "" then ptitle = "Playlist"
            count = SafeInt(playlist.trackCount)
            if count = 0 and type(playlist.tracks) = "roArray" then count = playlist.tracks.Count()
            key = NewItemKey("playlist")
            m.itemMap[key] = {kind: "open", openKind: "localPlaylist", id: SafeString(playlist.id), title: ptitle}
            AddCard(row, ptitle, "Playlist · " + Plural(count, "song"), CollectionThumb(playlist), key)
        end if
    end for
end sub

sub BuildHomeRows()
    BeginRows()
    AddNavRow()
    liked = FieldArray(m.library, "liked")
    disliked = FieldArray(m.library, "disliked")
    row = NewRow("Shortcuts", "card", true, 184, 232, 280)
    key = NewItemKey("liked")
    m.itemMap[key] = {kind: "liked"}
    AddCard(row, "Liked Songs", Plural(liked.Count(), "liked song"), FirstThumb(liked), key)
    key = NewItemKey("local")
    m.itemMap[key] = {kind: "open", openKind: "localPlaylist", id: "disliked-songs", title: "Disliked Songs"}
    AddCard(row, "Disliked Songs", Plural(disliked.Count(), "song"), FirstThumb(disliked), key)
    key = NewItemKey("search")
    m.itemMap[key] = {kind: "searchOpen"}
    AddCard(row, "Search", "Find songs", "", key)
    key = NewItemKey("library")
    m.itemMap[key] = {kind: "navLibrary"}
    AddCard(row, "Your Library", "Playlists and more", "", key)

    home = m.homeData
    if type(home) <> "roAssociativeArray" then home = DefaultHome()
    recent = FieldArray(home, "recent")
    if recent.Count() > 0 then AddTrackRow("Recently played", recent, {type: "recent", id: "recent", title: "Recently played"})
    playlists = FieldArray(m.library, "playlists")
    if playlists.Count() > 0 then AddPlaylistRow("Your playlists", playlists)
    if liked.Count() > 0 then AddTrackRow("Liked songs", liked, {type: "liked", id: "liked", title: "Liked Songs"})
    albums = FieldArray(home, "savedAlbums")
    if albums.Count() = 0 then albums = FieldArray(m.library, "savedAlbums")
    if albums.Count() > 0 then AddAlbumRow("Saved albums", albums)
    artists = FieldArray(home, "savedArtists")
    if artists.Count() = 0 then artists = FieldArray(m.library, "savedArtists")
    if artists.Count() > 0 then AddArtistRow("Followed artists", artists)
    shelves = FieldArray(home, "shelves")
    for each shelf in shelves
        if type(shelf) = "roAssociativeArray" then
            items = FieldArray(shelf, "items")
            if items.Count() > 0 then
                stitle = SafeString(shelf.title)
                if stitle = "" then stitle = "Made for you"
                AddShelfRow(stitle, items)
            end if
        end if
    end for
end sub

sub BuildLibraryRows()
    BeginRows()
    AddNavRow()
    lib = m.library
    if type(lib) <> "roAssociativeArray" then lib = DefaultLibrary()
    liked = FieldArray(lib, "liked")
    playlists = FieldArray(lib, "playlists")
    albums = FieldArray(lib, "savedAlbums")
    artists = FieldArray(lib, "savedArtists")
    row = NewRow("Liked songs", "card", true, 184, 232, 280)
    key = NewItemKey("liked")
    m.itemMap[key] = {kind: "liked"}
    AddCard(row, "Liked Songs", Plural(liked.Count(), "liked song"), FirstThumb(liked), key)
    if playlists.Count() > 0 then AddPlaylistRow("Playlists", playlists)
    if albums.Count() > 0 then AddAlbumRow("Saved albums", albums)
    if artists.Count() > 0 then AddArtistRow("Followed artists", artists)
    if playlists.Count() = 0 and albums.Count() = 0 and artists.Count() = 0 then
        row = NewRow("Your library", "tile", true, 520, 84, 132)
        key = NewItemKey("search")
        m.itemMap[key] = {kind: "searchOpen"}
        AddTile(row, "Find music to add", "Open Search and pick a song, album or artist", key)
    end if
end sub

sub BuildSettingsRows()
    BeginRows()
    AddNavRow()
    row = NewRow("Connection", "tile", true, 310, 84, 132)
    AddTile(row, "Server address", ServerAddressText(), "settings:server")
    AddTile(row, "Test connection", HealthSummary(), "settings:test")
    AddTile(row, "Reconnect", "Check server and session", "settings:reconnect")
    row = NewRow("Account and diagnostics", "tile", true, 310, 84, 132)
    accountText = m.accountName
    if accountText = "" then accountText = "Not signed in"
    AddTile(row, "Account", accountText, "settings:account")
    AddTile(row, "Log out", "Sign out on this Roku", "settings:logout")
    AddTile(row, "App version", "Musify Roku 1.0.0", "settings:about")
    AddTile(row, "Server status", HealthSummary(), "settings:test")
    AddTile(row, "Playback", "MP4 / AAC with Range seeking", "settings:about")
end sub

sub BuildDetailRows(data as Object, kind as String)
    BeginRows()
    AddNavRow()
    if kind = "artist" then
        top = FieldArray(data, "top_tracks")
        if top.Count() > 0 then
            AddTrackRow("Top songs", top, {type: "artist", id: SafeString(data.id), title: DetailTitle(data)})
        else
            AddEmptyDetailRow("No songs were found for this artist.")
        end if
        albums = FieldArray(data, "albums")
        if albums.Count() > 0 then AddAlbumRow("Albums", albums)
        videos = FieldArray(data, "videos")
        if videos.Count() > 0 then AddTrackRow("Videos", videos, {type: "artist", id: SafeString(data.id), title: DetailTitle(data)})
    else
        tracks = FieldArray(data, "tracks")
        if tracks.Count() > 0 then
            srcType = "playlist"
            if kind = "liked" then srcType = "liked"
            if kind = "album" then srcType = "album"
            source = {type: srcType, id: SafeString(data.id), title: DetailTitle(data)}
            rowTitle = "Songs"
            if kind = "album" then rowTitle = "Track list"
            AddTrackRow(rowTitle, tracks, source)
        else
            AddEmptyDetailRow("No songs are in this collection yet.")
        end if
    end if
end sub

sub BuildQueueRows()
    BeginRows()
    AddNavRow()
    row = NewRow("Up next", "card", true, 184, 232, 280)
    if m.queue.Count() = 0 then
        key = NewItemKey("info")
        m.itemMap[key] = {kind: "info"}
        AddCard(row, "Queue is empty", "Pick a song to start playing", "", key)
    else
        for i = 0 to m.queue.Count() - 1
            info = TrackFromValue(m.queue[i])
            subText = info.artist
            if i = m.queueIndex then subText = "Now playing · " + info.artist
            key = NewItemKey("queue")
            m.itemMap[key] = {kind: "queue", index: i}
            AddCard(row, info.title, subText, info.thumbnail, key)
        end for
    end if
end sub

sub ShowConnect(message as String)
    m.screen = "connect"
    m.stack = []
    m.loginPassword = ""
    m.nowPlaying.visible = false
    m.contentList.visible = true
    m.headerLogo.visible = true
    m.brandLabel.visible = true
    m.accountLabel.visible = true
    m.accountLabel.text = ""
    m.screenTitle.visible = true
    m.screenSubtitle.visible = true
    m.miniBar.visible = false
    m.loadingLabel.visible = false
    SetHeader("Connect to Musify", "Enter your server address. Example: http://192.168.1.100:8123")
    SetMessage(message)
    BeginRows()
    row = NewRow("Setup", "tile", true, 340, 84, 132)
    AddTile(row, "Server address", ServerAddressText(), "connect:edit")
    AddTile(row, "Connect", "Test the server and continue", "connect:connect")
    AddTile(row, "Help", "Start Musify with --host 0.0.0.0", "connect:help")
    focusCol = 0
    if m.serverUrl <> "" then focusCol = 1
    ApplyRows(0, focusCol)
end sub

sub ShowLogin(message as String, focusCol as Integer)
    m.screen = "login"
    m.stack = []
    m.nowPlaying.visible = false
    m.contentList.visible = true
    m.headerLogo.visible = true
    m.brandLabel.visible = true
    m.accountLabel.visible = true
    m.accountLabel.text = ""
    m.screenTitle.visible = true
    m.screenSubtitle.visible = true
    m.miniBar.visible = false
    m.loadingLabel.visible = false
    SetHeader("Sign in", "Server: " + ServerAddressText() + " · " + HealthSummary())
    SetMessage(message)
    BeginRows()
    row = NewRow("Account", "tile", true, 330, 84, 132)
    nameSub = "Not set"
    if m.loginName <> "" then nameSub = m.loginName
    passwordSub = "Not set"
    if m.loginPassword <> "" then passwordSub = "Entered"
    AddTile(row, "Account name", nameSub, "login:name")
    AddTile(row, "Password", passwordSub, "login:password")
    AddTile(row, "Sign in", "Use your Musify account", "login:signin")
    AddTile(row, "Change server", ServerAddressText(), "login:server")
    if focusCol < 0 or focusCol > 3 then
        if m.loginName = "" then
            focusCol = 0
        else if m.loginPassword = "" then
            focusCol = 1
        else
            focusCol = 2
        end if
    end if
    ApplyRows(0, focusCol)
end sub

function GreetingText() as String
    dt = CreateObject("roDateTime")
    dt.ToLocalTime()
    hour = dt.GetHours()
    if hour < 12 then return "Good morning"
    if hour < 18 then return "Good afternoon"
    return "Good evening"
end function

sub ShowHome(fetchHome as Boolean, focusRow as Integer, focusCol as Integer)
    m.screen = "home"
    SetMessage("")
    ShowMainChrome()
    subtitle = "Your music on Musify"
    if m.accountName <> "" then subtitle = "Welcome back, " + m.accountName
    SetHeader(GreetingText(), subtitle)
    if fetchHome or type(m.homeData) <> "roAssociativeArray" then
        if type(m.homeData) <> "roAssociativeArray" then
            m.homePendingFocus = [focusRow, focusCol]
            m.rows = []
            m.itemMap = {}
            m.contentList.visible = false
            m.loadingLabel.text = "Loading your home..."
            m.loadingLabel.visible = true
        else
            m.homePendingFocus = invalid
        end if
        RequestJSON("home", "GET", "/api/home", "")
        if type(m.homeData) <> "roAssociativeArray" then return
    end if
    m.loadingLabel.visible = false
    BuildHomeRows()
    ApplyRows(focusRow, focusCol)
end sub

sub ShowSearch(focusRow as Integer, focusCol as Integer)
    m.screen = "search"
    SetMessage("")
    ShowMainChrome()
    SetHeader("Search", "Find songs on YouTube Music")
    BeginRows()
    AddNavRow()
    row = NewRow("Search", "tile", true, 380, 84, 132)
    key = NewItemKey("search")
    m.itemMap[key] = {kind: "searchOpen"}
    subText = "Press OK to type a song, artist or album"
    if m.searchQuery <> "" then subText = "Current search: " + m.searchQuery
    AddTile(row, "Search songs", subText, key)
    recents = FieldArray(m.library, "recentSearches")
    if recents.Count() > 0 and m.searchQuery = "" then
        rrow = NewRow("Recent searches", "tile", true, 280, 84, 132)
        for each query in recents
            qs = SafeString(query)
            if qs <> "" then
                key = NewItemKey("recent")
                m.itemMap[key] = {kind: "recentSearch", query: qs}
                AddTile(rrow, Ellipsize(qs, 20), "Press OK to search again", key)
            end if
        end for
    end if
    if m.searchError <> "" then
        erow = NewRow("Search results", "tile", true, 460, 84, 132)
        key = NewItemKey("search")
        m.itemMap[key] = {kind: "searchOpen"}
        AddTile(erow, "Search failed. Press OK to try again.", Ellipsize(m.searchError, 44), key)
    else if type(m.searchTracks) = "roArray" then
        if m.searchTracks.Count() > 0 then
            AddTrackRow("Songs for " + Ellipsize(m.searchQuery, 30), m.searchTracks, {type: "search", id: "", title: "Search: " + m.searchQuery})
        else
            erow = NewRow("Search results", "tile", true, 460, 84, 132)
            key = NewItemKey("search")
            m.itemMap[key] = {kind: "searchOpen"}
            AddTile(erow, "No songs found", "Press OK to search for something else", key)
        end if
    end if
    if focusRow = -2 then focusRow = m.rows.Count() - 1
    if focusRow < 0 or focusRow >= m.rows.Count() then focusRow = 1
    if focusCol < 0 then focusCol = 0
    m.loadingLabel.visible = false
    ApplyRows(focusRow, focusCol)
end sub

sub ShowLibrary(fetch as Boolean, focusRow as Integer, focusCol as Integer)
    m.screen = "library"
    SetMessage("")
    ShowMainChrome()
    SetHeader("Your Library", "Liked songs, playlists, albums and artists")
    if fetch then
        if type(m.library) <> "roAssociativeArray" then
            m.rows = []
            m.itemMap = {}
            m.contentList.visible = false
            m.loadingLabel.text = "Loading your library..."
            m.loadingLabel.visible = true
        end if
        RequestJSON("library", "GET", "/api/library", "")
    end if
    if type(m.library) <> "roAssociativeArray" then return
    m.loadingLabel.visible = false
    BuildLibraryRows()
    ApplyRows(focusRow, focusCol)
end sub

sub ShowSettings(focusRow as Integer, focusCol as Integer)
    m.screen = "settings"
    ShowMainChrome()
    SetHeader("Settings", "Connection, account and diagnostics")
    SetMessage(m.settingsMessage)
    m.loadingLabel.visible = false
    BuildSettingsRows()
    ApplyRows(focusRow, focusCol)
end sub

function DetailSubtitle(data as Dynamic, kind as String) as String
    if type(data) <> "roAssociativeArray" then return ""
    if kind = "artist" then
        top = FieldArray(data, "top_tracks")
        return "Artist · " + Plural(top.Count(), "popular song")
    end if
    tracks = FieldArray(data, "tracks")
    if kind = "liked" then return "Playlist · You · " + Plural(tracks.Count(), "song")
    if kind = "album" then
        subText = "Album"
        artist = SafeString(data.artist)
        if artist <> "" then subText = subText + " · " + artist
        year = SafeString(data.year)
        if year <> "" then subText = subText + " · " + year
        return subText + " · " + Plural(tracks.Count(), "song")
    end if
    author = SafeString(data.author)
    if author = "" then author = "YouTube Music"
    return "Playlist · " + author + " · " + Plural(tracks.Count(), "song")
end function

sub RenderDetail(data as Object, kind as String, focusRow as Integer, focusCol as Integer)
    ShowMainChrome()
    SetHeader(DetailTitle(data), DetailSubtitle(data, kind))
    SetMessage("")
    BuildDetailRows(data, kind)
    m.loadingLabel.visible = false
    ApplyRows(focusRow, focusCol)
end sub

sub ShowDetailMessage(title as String, text as String)
    m.screen = "detail"
    ShowMainChrome()
    SetHeader(title, "")
    SetMessage("")
    BeginRows()
    AddNavRow()
    AddEmptyDetailRow(text)
    m.loadingLabel.visible = false
    ApplyRows(0, 0)
end sub

sub ShowLiked(focusRow as Integer, focusCol as Integer)
    m.screen = "detail"
    m.detailKind = "liked"
    m.detailId = "liked"
    m.detailKey = "liked|liked"
    liked = FieldArray(m.library, "liked")
    data = {type: "liked", id: "liked", title: "Liked Songs", tracks: liked}
    RenderDetail(data, "liked", focusRow, focusCol)
end sub

sub ShowLocalPlaylist(id as String, focusRow as Integer, focusCol as Integer)
    m.detailKind = "localPlaylist"
    m.detailId = id
    m.detailKey = "localPlaylist|" + id
    playlist = FindLocalPlaylist(m.library, id)
    if type(playlist) <> "roAssociativeArray" then
        ShowDetailMessage("Playlist not found", "This playlist is not in your library.")
        return
    end if
    data = playlist
    if DetailTitle(data) = "Untitled" then data.title = "Playlist"
    m.screen = "detail"
    RenderDetail(data, "localPlaylist", focusRow, focusCol)
end sub

sub ShowDetail(kind as String, id as String, focusRow as Integer, focusCol as Integer)
    if kind = "liked" then
        ShowLiked(focusRow, focusCol)
        return
    end if
    if kind = "localPlaylist" then
        ShowLocalPlaylist(id, focusRow, focusCol)
        return
    end if
    cacheKey = kind + "|" + id
    if m.detailCache.DoesExist(cacheKey) then
        data = m.detailCache[cacheKey]
        if type(data) = "roAssociativeArray" then
            m.screen = "detail"
            m.detailKind = kind
            m.detailId = id
            m.detailKey = cacheKey
            RenderDetail(data, kind, focusRow, focusCol)
            return
        end if
    end if
    m.screen = "detail"
    m.detailKind = kind
    m.detailId = id
    m.detailKey = cacheKey
    m.detailFocusRow = focusRow
    m.detailFocusCol = focusCol
    ShowMainChrome()
    SetHeader("Loading...", "")
    SetMessage("")
    m.contentList.visible = false
    m.loadingLabel.text = "Loading from YouTube Music..."
    m.loadingLabel.visible = true
    path = ""
    if kind = "album" then
        path = "/api/album/" + UrlEncode(id)
    else if kind = "artist" then
        path = "/api/artist/" + UrlEncode(id)
    else
        path = "/api/yt/playlist/" + UrlEncode(id)
    end if
    RequestJSON("detail:" + kind + ":" + id, "GET", path, "")
end sub

sub ShowQueue(focusRow as Integer, focusCol as Integer)
    m.screen = "queue"
    ShowMainChrome()
    SetHeader("Queue", "Upcoming songs and the current track")
    SetMessage("")
    m.loadingLabel.visible = false
    BuildQueueRows()
    ApplyRows(focusRow, focusCol)
end sub

sub ShowNowPlaying(focusCol as Integer)
    m.screen = "nowplaying"
    m.contentList.visible = false
    m.nowPlaying.visible = true
    m.headerLogo.visible = false
    m.brandLabel.visible = false
    m.accountLabel.visible = false
    m.screenTitle.visible = false
    m.screenSubtitle.visible = false
    m.messageLabel.visible = false
    m.loadingLabel.visible = false
    m.miniBar.visible = false
    m.npAccount.text = m.accountName
    if focusCol < 0 or focusCol > 6 then focusCol = 2
    m.npFocus = focusCol
    UpdateNowPlayingUI()
    m.npControls.setFocus(true)
    m.npControls.jumpToRowItem = [0, focusCol]
end sub

sub UpdateMiniBar()
    showBar = (m.screen <> "nowplaying" and m.screen <> "connect" and m.screen <> "login" and m.screen <> "boot" and m.token <> "" and m.queueIndex >= 0 and m.queueIndex < m.queue.Count())
    if not showBar then
        m.miniBar.visible = false
        return
    end if
    info = TrackFromValue(m.queue[m.queueIndex])
    m.miniTitle.text = Ellipsize(info.title, 70)
    subText = info.artist
    if info.album <> "" then subText = subText + " · " + info.album
    m.miniArtist.text = Ellipsize(subText, 80)
    if info.thumbnail <> "" then
        m.miniArt.uri = info.thumbnail
        m.miniArt.visible = true
    else
        m.miniArt.uri = ""
        m.miniArt.visible = false
    end if
    stateText = "Paused"
    if m.audioError <> "" then
        stateText = "Playback error"
    else if m.audioState = "playing" then
        stateText = "Playing"
    else if m.audioState = "buffering" or m.audioState = "loading" then
        stateText = "Buffering..."
    else if m.audioState = "finished" then
        stateText = "Finished"
    else if not m.loaded then
        stateText = "Paused at " + FormatTime(m.position)
    end if
    m.miniState.text = stateText + " · Play/Pause key"
    m.miniBar.visible = true
end sub

sub UpdateNowPlayingUI()
    track = invalid
    if m.queueIndex >= 0 and m.queueIndex < m.queue.Count() then track = m.queue[m.queueIndex]
    if track <> invalid then
        info = TrackFromValue(track)
        m.npTitle.text = Ellipsize(info.title, 36)
        m.npArtist.text = Ellipsize(info.artist, 52)
        if info.album <> "" then
            m.npAlbum.text = Ellipsize("Album · " + info.album, 64)
        else
            m.npAlbum.text = ""
        end if
        m.npArtInitial.text = FirstLetter(info.title)
        if info.thumbnail <> "" then
            m.npArt.uri = info.thumbnail
            m.npArt.visible = true
        else
            m.npArt.uri = ""
            m.npArt.visible = false
        end if
        if m.duration <= 0 then m.duration = info.duration
    else
        m.npTitle.text = "Nothing playing"
        m.npArtist.text = "Pick a song from Home, Search or Library"
        m.npAlbum.text = ""
        m.npArtInitial.text = "M"
        m.npArt.uri = ""
        m.npArt.visible = false
    end if
    total = SafeFloat(m.duration)
    cur = SafeFloat(m.position)
    if total < 0 then total = 0
    if cur < 0 then cur = 0
    if total > 0 and cur > total then cur = total
    ratio = 0
    if total > 0 then ratio = cur / total
    barWidth = Int(740 * ratio)
    if barWidth < 1 then barWidth = 1
    m.npProgressFill.width = barWidth
    m.npTimeCur.text = FormatTime(cur)
    m.npTimeTotal.text = FormatTime(total)
    stateText = "Nothing queued"
    if m.audioError <> "" then
        stateText = "Playback error: " + m.audioError
    else if track = invalid then
        stateText = "Nothing queued"
    else if m.audioState = "buffering" or m.audioState = "loading" then
        stateText = "Buffering..."
    else if m.audioState = "playing" then
        stateText = "Playing"
    else if m.audioState = "paused" then
        stateText = "Paused"
    else if m.audioState = "finished" then
        stateText = "Finished"
    else if not m.loaded then
        stateText = "Paused"
    else
        stateText = "Ready"
    end if
    if track <> invalid then
        shuffleText = "Shuffle off"
        if m.shuffle then shuffleText = "Shuffle on"
        repeatText = "Repeat off"
        if m.repeatMode = "all" then repeatText = "Repeat all"
        if m.repeatMode = "one" then repeatText = "Repeat one"
        stateText = stateText + " · " + shuffleText + " · " + repeatText
    end if
    m.npState.text = Ellipsize(stateText, 80)
end sub

sub RefreshPlayerUI()
    UpdateMiniBar()
    if m.screen = "nowplaying" then UpdateNowPlayingUI()
end sub

sub OnContentFocused(evt as Object)
    data = evt.getData()
    if type(data) = "roArray" and data.Count() >= 2 then
        m.currentFocusRow = SafeInt(data[0])
        m.currentFocusCol = SafeInt(data[1])
    end if
end sub

sub OnContentSelected(evt as Object)
    data = evt.getData()
    if type(data) <> "roArray" or data.Count() < 2 then return
    rowIndex = SafeInt(data[0])
    itemIndex = SafeInt(data[1])
    content = m.contentList.content
    if content = invalid then return
    row = content.getChild(rowIndex)
    if row = invalid then return
    item = row.getChild(itemIndex)
    if item = invalid then return
    key = SafeString(item.itemKey)
    m.currentFocusRow = rowIndex
    m.currentFocusCol = itemIndex
    if key <> "" then HandleKey(key)
end sub

sub OnControlSelected(evt as Object)
    data = evt.getData()
    if type(data) <> "roArray" or data.Count() < 2 then return
    col = SafeInt(data[1])
    m.npFocus = col
    content = m.npControls.content
    if content = invalid then return
    row = content.getChild(0)
    if row = invalid then return
    item = row.getChild(col)
    if item = invalid then return
    key = SafeString(item.itemKey)
    if key <> "" then HandleKey(key)
end sub

sub OpenInput(title as String, initial as String, secure as Boolean, handler as String)
    if m.keyboardDialog <> invalid then return
    dlg = CreateObject("roSGNode", "KeyboardDialog")
    if dlg = invalid then
        ShowToast("The Roku keyboard is not available on this device.")
        return
    end if
    dlg.title = title
    dlg.buttons = ["OK", "Cancel"]
    dlg.text = initial
    if secure then
        dlg.keyboard.textEditBox.secureMode = true
    end if
    dlg.observeField("buttonSelected", "OnKeyboardButton")
    dlg.observeField("wasClosed", "OnKeyboardClosed")
    m.keyboardDialog = dlg
    m.inputHandler = handler
    m.top.dialog = dlg
end sub

sub OnKeyboardClosed(evt as Object)
    m.keyboardDialog = invalid
    m.refocusTicks = 1
end sub

sub OnKeyboardButton(evt as Object)
    dlg = evt.getRoSGNode()
    if dlg = invalid then dlg = m.keyboardDialog
    if dlg = invalid then return
    index = SafeInt(evt.getData())
    value = SafeString(dlg.text)
    handler = m.inputHandler
    dlg.close = true
    m.keyboardDialog = invalid
    m.inputHandler = ""
    m.refocusTicks = 1
    if index = 0 and handler <> "" then HandleInput(handler, value)
end sub

sub HandleInput(handler as String, value as String)
    if handler = "connectServer" then
        url = NormalizeServerUrl(value)
        if not IsValidServerUrl(url) then
            ShowConnect("Enter a valid address, for example http://192.168.1.100:8123")
            return
        end if
        m.serverUrl = url
        SaveSetting("serverUrl", url)
        ShowConnect("Testing connection...")
        RequestHealth("connect")
    else if handler = "loginName" then
        m.loginName = TrimText(value)
        ShowLogin("", 1)
    else if handler = "loginPassword" then
        m.loginPassword = value
        ShowLogin("", 2)
    else if handler = "search" then
        query = TrimText(value)
        if query <> "" then RunSearch(query)
    else if handler = "settingsServer" then
        url = NormalizeServerUrl(value)
        focus = CurrentFocus()
        if not IsValidServerUrl(url) then
            m.settingsMessage = "Enter a valid address, for example http://192.168.1.100:8123"
            ShowSettings(focus[0], focus[1])
            return
        end if
        m.serverUrl = url
        SaveSetting("serverUrl", url)
        m.settingsMessage = "Testing connection..."
        ShowSettings(focus[0], focus[1])
        RequestHealth("reconnect")
    end if
end sub

sub SubmitLogin()
    name = TrimText(m.loginName)
    if name = "" then
        ShowLogin("Enter your account name.", 0)
        return
    end if
    if m.loginPassword = "" then
        ShowLogin("Enter your password.", 1)
        return
    end if
    ShowLogin("Signing in...", 2)
    body = {name: name, password: m.loginPassword}
    RequestJSON("login", "POST", "/api/auth/login", JsonEncode(body))
end sub

sub HandleNav(key as String)
    if key = "nav:home" then
        if m.screen <> "home" then
            PushCurrent()
            ShowHome(false, 0, 0)
        else
            m.contentList.setFocus(true)
        end if
    else if key = "nav:search" then
        if m.screen = "search" then
            OpenInput("Search songs", m.searchQuery, false, "search")
        else
            PushCurrent()
            ShowSearch(1, 0)
            OpenInput("Search songs", m.searchQuery, false, "search")
        end if
    else if key = "nav:library" then
        if m.screen <> "library" then
            PushCurrent()
            ShowLibrary(true, 1, 0)
        else
            ShowLibrary(true, m.currentFocusRow, m.currentFocusCol)
        end if
    else if key = "nav:settings" then
        if m.screen <> "settings" then
            PushCurrent()
            m.settingsMessage = ""
            ShowSettings(1, 0)
        end if
    else if key = "nav:nowplaying" then
        if m.screen <> "nowplaying" then
            PushCurrent()
            ShowNowPlaying(m.npFocus)
        end if
    end if
end sub

function NavigateBack() as Boolean
    if m.keyboardDialog <> invalid then return false
    if m.screen = "login" then
        ShowConnect("")
        return true
    end if
    if m.screen = "connect" or m.screen = "boot" then return false
    if m.stack.Count() > 0 then
        entry = m.stack[m.stack.Count() - 1]
        m.stack.Delete(m.stack.Count() - 1)
        RestoreEntry(entry)
        return true
    end if
    if m.screen = "home" then return false
    ShowHome(false, 0, 0)
    return true
end function

sub PushCurrent()
    if m.screen = "boot" or m.screen = "connect" or m.screen = "login" or m.screen = "" then return
    focus = CurrentFocus()
    if m.stack.Count() >= 20 then m.stack.Delete(0)
    m.stack.Push({screen: m.screen, detailKind: m.detailKind, detailId: m.detailId, row: focus[0], col: focus[1]})
end sub

sub RestoreEntry(entry as Object)
    s = SafeString(entry.screen)
    if s = "home" then
        ShowHome(false, SafeInt(entry.row), SafeInt(entry.col))
    else if s = "search" then
        ShowSearch(SafeInt(entry.row), SafeInt(entry.col))
    else if s = "library" then
        ShowLibrary(false, SafeInt(entry.row), SafeInt(entry.col))
    else if s = "settings" then
        ShowSettings(SafeInt(entry.row), SafeInt(entry.col))
    else if s = "detail" then
        ShowDetail(SafeString(entry.detailKind), SafeString(entry.detailId), SafeInt(entry.row), SafeInt(entry.col))
    else if s = "nowplaying" then
        ShowNowPlaying(SafeInt(entry.col))
    else if s = "queue" then
        ShowQueue(SafeInt(entry.row), SafeInt(entry.col))
    else
        ShowHome(false, 0, 0)
    end if
end sub

sub HandleKey(key as String)
    if Left(key, 4) = "nav:" then
        HandleNav(key)
        return
    end if
    if key = "connect:edit" then
        OpenInput("Musify server address", m.serverUrl, false, "connectServer")
        return
    else if key = "connect:connect" then
        if not IsValidServerUrl(m.serverUrl) then
            ShowConnect("Enter a valid server address first, for example http://192.168.1.100:8123")
        else
            ShowConnect("Testing connection...")
            RequestHealth("connect")
        end if
        return
    else if key = "connect:help" then
        ShowToast("Run Musify with --host 0.0.0.0 on the same Wi-Fi. Port 8123 is the default.")
        return
    else if key = "login:name" then
        OpenInput("Musify account name", m.loginName, false, "loginName")
        return
    else if key = "login:password" then
        OpenInput("Password", "", true, "loginPassword")
        return
    else if key = "login:signin" then
        SubmitLogin()
        return
    else if key = "login:server" then
        ShowConnect("")
        return
    else if key = "settings:server" then
        OpenInput("Musify server address", m.serverUrl, false, "settingsServer")
        return
    else if key = "settings:test" then
        m.settingsMessage = "Testing connection..."
        ShowSettings(m.currentFocusRow, m.currentFocusCol)
        RequestHealth("settings")
        return
    else if key = "settings:reconnect" then
        m.settingsMessage = "Checking server and session..."
        ShowSettings(m.currentFocusRow, m.currentFocusCol)
        RequestHealth("reconnect")
        return
    else if key = "settings:logout" then
        savedName = m.accountName
        RequestJSON("logout", "POST", "/api/auth/logout", "{}")
        ClearSession()
        m.loginName = savedName
        ShowLogin("You signed out.", 2)
        return
    else if key = "settings:account" then
        if m.accountName <> "" then
            ShowToast("Signed in as " + m.accountName)
        else
            ShowToast("Not signed in")
        end if
        return
    else if key = "settings:about" then
        ShowToast("Musify Roku 1.0.0 · " + HealthSummary())
        return
    else if key = "ctl:shuffle" then
        ToggleShuffle()
        return
    else if key = "ctl:prev" then
        PreviousTrack()
        return
    else if key = "ctl:play" then
        TogglePlayPause()
        return
    else if key = "ctl:next" then
        NextTrack(true)
        return
    else if key = "ctl:repeat" then
        CycleRepeat()
        return
    else if key = "ctl:queue" then
        PushCurrent()
        ShowQueue(1, 0)
        return
    else if key = "ctl:back" then
        NavigateBack()
        return
    end if
    meta = invalid
    if m.itemMap.DoesExist(key) then meta = m.itemMap[key]
    if type(meta) <> "roAssociativeArray" then return
    kind = SafeString(meta.kind)
    if kind = "track" then
        ctx = m.itemMap[meta.rowKey]
        if type(ctx) = "roAssociativeArray" then PlayQueue(ctx.tracks, SafeInt(meta.index), ctx.source)
    else if kind = "singleTrack" then
        info = TrackFromValue(meta.track)
        PlayQueue([meta.track], 0, {type: "track", id: info.id, title: info.title})
    else if kind = "liked" then
        PushCurrent()
        ShowLiked(1, 0)
    else if kind = "open" then
        openKind = SafeString(meta.openKind)
        if openKind = "localPlaylist" then
            PushCurrent()
            ShowLocalPlaylist(SafeString(meta.id), 1, 0)
        else if openKind = "album" or openKind = "artist" or openKind = "playlist" or openKind = "remotePlaylist" then
            PushCurrent()
            if openKind = "playlist" then openKind = "remotePlaylist"
            ShowDetail(openKind, SafeString(meta.id), 1, 0)
        else
            ShowToast("This item type is not supported.")
        end if
    else if kind = "searchOpen" then
        if m.screen <> "search" then
            PushCurrent()
            ShowSearch(1, 0)
        end if
        OpenInput("Search songs", m.searchQuery, false, "search")
    else if kind = "recentSearch" then
        query = SafeString(meta.query)
        if query <> "" then RunSearch(query)
    else if kind = "queue" then
        idx = SafeInt(meta.index)
        if idx >= 0 and idx < m.queue.Count() then StartTrack(idx, 0)
    else if kind = "navLibrary" then
        HandleNav("nav:library")
    end if
end sub

function NewRequestTag(tag as String) as String
    m.reqSeq = m.reqSeq + 1
    return tag + "|" + Str(m.reqSeq).Trim()
end function

sub RequestJSON(tag as String, method as String, path as String, body as String)
    if m.serverUrl = "" then
        HandleApiResult(tag, 0, "", "", "No server address is set.")
        return
    end if
    task = CreateObject("roSGNode", "ApiTask")
    fullTag = NewRequestTag(tag)
    task.tag = fullTag
    task.method = method
    task.url = BuildApiUrl(m.serverUrl, path)
    task.body = body
    task.sessionToken = m.token
    task.timeoutSeconds = 30
    task.observeField("done", "OnApiDone")
    m.requests[fullTag] = task
    m.top.appendChild(task)
    task.control = "RUN"
end sub

sub OnApiDone(evt as Object)
    task = evt.getRoSGNode()
    if task = invalid then return
    fullTag = SafeString(task.tag)
    status = SafeInt(task.statusCode)
    text = SafeString(task.responseText)
    headers = SafeString(task.responseHeaders)
    netError = SafeString(task.errorMessage)
    if m.requests.DoesExist(fullTag) then m.requests.Delete(fullTag)
    m.top.removeChild(task)
    parts = fullTag.Split("|")
    tag = parts[0]
    HandleApiResult(tag, status, text, headers, netError)
end sub

function ErrorFromResponse(status as Integer, data as Dynamic, netError as String, fallback as String) as String
    if netError <> "" then return netError
    if type(data) = "roAssociativeArray" then
        message = SafeString(data.error)
        if message <> "" then return message
    end if
    if status > 0 then return fallback + " (" + Str(status).Trim() + ")"
    return fallback
end function

sub RequestHealth(purpose as String)
    m.healthPurpose = purpose
    RequestJSON("health", "GET", "/api/health", "")
end sub

sub ValidateSession(purpose as String)
    m.sessionPurpose = purpose
    RequestJSON("session", "GET", "/api/auth/session", "")
end sub

sub HandleApiResult(tag as String, status as Integer, text as String, headers as String, netError as String)
    data = invalid
    if status > 0 and text <> "" then data = ParseJsonValue(text)
    if tag = "health" then
        HandleHealthResult(status, data, netError)
    else if tag = "session" then
        HandleSessionResult(status, data, netError)
    else if tag = "login" then
        HandleLoginResult(status, data, headers, netError)
    else if tag = "library" then
        HandleLibraryResult(status, data, netError)
    else if tag = "state" then
        HandleStateResult(status, data, netError)
    else if tag = "stateSave" then
        m.savePending = false
        if status = 401 then ExpireSession("Your session ended. Sign in again.")
    else if tag = "home" then
        HandleHomeResult(status, data, netError)
    else if tag = "search" then
        HandleSearchResult(status, data, netError)
    else if tag = "recentSearch" then
        if status = 200 and type(data) = "roAssociativeArray" and type(m.library) = "roAssociativeArray" then
            list = data.recentSearches
            if type(list) = "roArray" then m.library.recentSearches = list
        end if
    else if tag = "recent" then
        if status = 200 and type(data) = "roAssociativeArray" and type(m.library) = "roAssociativeArray" then
            list = data.recent
            if type(list) = "roArray" then m.library.recent = list
        end if
    else if tag = "logout" then
        ' Session is already cleared on the device.
    else if Left(tag, 7) = "detail:" then
        parts = tag.Split(":")
        if parts.Count() >= 3 then HandleDetailResult(parts[1], parts[2], status, data, netError)
    end if
end sub

sub HandleHealthResult(status as Integer, data as Dynamic, netError as String)
    ok = false
    if status = 200 and type(data) = "roAssociativeArray" then
        if data.ok = true then ok = true
    end if
    if not ok then
        errText = "Could not reach the Musify server. Check the address and Wi-Fi."
        if netError <> "" then
            errText = netError
        else if type(data) = "roAssociativeArray" then
            message = SafeString(data.error)
            if message <> "" then errText = message
        end if
        m.lastHealthError = errText
        if m.screen = "settings" then
            m.settingsMessage = "Connection failed: " + errText
            ShowSettings(m.currentFocusRow, m.currentFocusCol)
            ShowToast("Connection failed: " + errText)
        else
            ShowConnect("Could not connect: " + errText)
        end if
        return
    end if
    m.health = data
    m.lastHealthError = ""
    purpose = m.healthPurpose
    summary = HealthSummary()
    if purpose = "settings" then
        SaveSetting("serverUrl", m.serverUrl)
        m.settingsMessage = "Connected: " + summary
        ShowSettings(m.currentFocusRow, m.currentFocusCol)
        return
    end if
    SaveSetting("serverUrl", m.serverUrl)
    if m.token <> "" then
        if m.screen = "connect" then ShowConnect("Connected. Checking your session...")
        ValidateSession(purpose)
    else
        ShowLogin("Connected to " + summary + ". Sign in to continue.", -1)
    end if
end sub

sub HandleSessionResult(status as Integer, data as Dynamic, netError as String)
    if status = 200 and type(data) = "roAssociativeArray" then
        if data.authenticated = true and type(data.account) = "roAssociativeArray" then
            m.account = data.account
            name = SafeString(data.account.name)
            if name <> "" then m.accountName = name
            if m.accountName = "" then m.accountName = m.loginName
            SaveSetting("accountName", m.accountName)
            m.accountLabel.text = m.accountName
            LoadAccountData()
            return
        end if
        ExpireSession("Your session ended. Sign in again.")
        return
    end if
    if status = 401 then
        ExpireSession("Your session ended. Sign in again.")
        return
    end if
    errText = ErrorFromResponse(status, data, netError, "Could not check your session")
    if m.screen = "settings" then
        m.settingsMessage = "Could not check session: " + errText
        ShowSettings(m.currentFocusRow, m.currentFocusCol)
    else
        ShowConnect("Could not reach the Musify server: " + errText)
    end if
end sub

sub HandleLoginResult(status as Integer, data as Dynamic, headers as String, netError as String)
    if status = 200 or status = 201 then
        token = ExtractSessionToken(headers, "")
        if token = "" then
            ShowLogin("The server did not return a session token. Check the server version.", 2)
            return
        end if
        m.token = token
        SaveSetting("sessionToken", token)
        m.account = invalid
        name = ""
        if type(data) = "roAssociativeArray" and type(data.account) = "roAssociativeArray" then
            m.account = data.account
            name = SafeString(data.account.name)
        end if
        if name = "" then name = m.loginName
        m.accountName = name
        m.loginName = name
        SaveSetting("accountName", name)
        m.loginPassword = ""
        m.accountLabel.text = name
        LoadAccountData()
        return
    end if
    if status = 401 or status = 403 then
        ShowLogin("Incorrect account name or password.", 2)
        return
    end if
    errText = ErrorFromResponse(status, data, netError, "Sign in failed")
    ShowLogin(errText, 2)
end sub

sub LoadAccountData()
    m.libraryDone = false
    m.stateDone = false
    m.library = invalid
    m.dislikedIds = {}
    m.homeData = invalid
    m.homePendingFocus = invalid
    m.searchTracks = invalid
    m.searchQuery = ""
    m.searchError = ""
    m.detailCache = {}
    m.stack = []
    m.loginPassword = ""
    ShowBootLoading("Loading your music...")
    RequestJSON("library", "GET", "/api/library", "")
    RequestJSON("state", "GET", "/api/state", "")
end sub

sub CheckAccountLoaded()
    if not (m.libraryDone and m.stateDone) then return
    if m.screen <> "boot" then return
    ShowHome(true, 0, 0)
end sub

sub RestorePlayerState(state as Object)
    if type(state) <> "roAssociativeArray" then return
    m.queue = FieldArray(state, "tracks")
    m.queueIndex = SafeInt(state.index)
    if m.queueIndex < 0 or m.queueIndex >= m.queue.Count() then m.queueIndex = -1
    m.queueOrder = FieldArray(state, "order")
    m.shuffle = (state.shuffle = true)
    m.repeatMode = SafeString(state.repeat)
    if m.repeatMode <> "all" and m.repeatMode <> "one" then m.repeatMode = "off"
    m.source = invalid
    if type(state.source) = "roAssociativeArray" then m.source = state.source
    m.position = SafeFloat(state.position)
    if m.position < 0 then m.position = 0
    m.pendingSeek = m.position
    m.loaded = false
    m.audioState = "none"
    m.audioError = ""
    m.duration = 0
    if m.queueIndex >= 0 then m.duration = TrackFromValue(m.queue[m.queueIndex]).duration
    if m.queue.Count() > 0 and m.queueOrder.Count() <> m.queue.Count() then m.queueOrder = MakeOrder(m.queue.Count(), m.shuffle)
    RefreshPlayerUI()
end sub

sub ClearSession()
    m.token = ""
    m.account = invalid
    m.accountName = ""
    m.library = invalid
    m.dislikedIds = {}
    m.homeData = invalid
    m.homePendingFocus = invalid
    m.searchTracks = invalid
    m.searchQuery = ""
    m.searchError = ""
    m.detailCache = {}
    m.detailKind = ""
    m.detailId = ""
    m.detailKey = ""
    m.stack = []
    m.loginPassword = ""
    m.rows = []
    m.rowSpecs = []
    m.itemMap = {}
    DeleteSetting("sessionToken")
    DeleteSetting("accountName")
    m.audio.control = "stop"
    m.loaded = false
    m.queue = []
    m.queueIndex = -1
    m.queueOrder = []
    m.shuffle = false
    m.repeatMode = "off"
    m.source = invalid
    m.position = 0.0
    m.pendingSeek = 0.0
    m.duration = 0.0
    m.audioState = "none"
    m.audioError = ""
    m.savePending = false
    m.miniBar.visible = false
    m.nowPlaying.visible = false
end sub

sub ExpireSession(message as String)
    savedName = m.accountName
    if savedName = "" then savedName = m.loginName
    ClearSession()
    m.loginName = savedName
    ShowLogin(message, -1)
end sub

sub HandleSessionExpired()
    ExpireSession("Your session ended. Sign in again.")
end sub

sub HandleLibraryResult(status as Integer, data as Dynamic, netError as String)
    if status = 401 then
        ExpireSession("Your session ended. Sign in again.")
        return
    end if
    if m.token = "" then return
    hadRows = (m.rows.Count() > 0)
    errText = ""
    if status = 200 and type(data) = "roAssociativeArray" then
        m.library = data
        m.dislikedIds = MakeDislikedMap(data)
        m.libraryError = ""
    else
        errText = ErrorFromResponse(status, data, netError, "Could not load your library")
        m.libraryError = errText
        if type(m.library) <> "roAssociativeArray" then m.library = DefaultLibrary()
    end if
    if m.screen = "boot" then
        m.libraryDone = true
        CheckAccountLoaded()
        return
    end if
    if m.screen = "library" then
        focus = [1, 0]
        if hadRows then focus = CurrentFocus()
        BuildLibraryRows()
        m.loadingLabel.visible = false
        ApplyRows(SafeInt(focus[0]), SafeInt(focus[1]))
        if errText <> "" then ShowToast("Library refresh failed: " + errText)
    else if errText <> "" then
        ShowToast("Library refresh failed: " + errText)
    end if
    RefreshPlayerUI()
end sub

sub HandleStateResult(status as Integer, data as Dynamic, netError as String)
    if status = 401 then
        ExpireSession("Your session ended. Sign in again.")
        return
    end if
    if m.token = "" then return
    if status = 200 and type(data) = "roAssociativeArray" then RestorePlayerState(NormalizePlayerState(data))
    m.stateDone = true
    CheckAccountLoaded()
end sub

sub HandleHomeResult(status as Integer, data as Dynamic, netError as String)
    if status = 401 then
        ExpireSession("Your session ended. Sign in again.")
        return
    end if
    errText = ""
    if status = 200 and type(data) = "roAssociativeArray" then
        m.homeData = data
        m.homeError = ""
    else
        errText = ErrorFromResponse(status, data, netError, "Home could not load")
        m.homeError = errText
        if type(m.homeData) <> "roAssociativeArray" then m.homeData = DefaultHome()
    end if
    if m.screen = "home" then
        focus = m.homePendingFocus
        if type(focus) <> "roArray" then focus = CurrentFocus()
        m.homePendingFocus = invalid
        BuildHomeRows()
        m.loadingLabel.visible = false
        ApplyRows(SafeInt(focus[0]), SafeInt(focus[1]))
        if errText <> "" then ShowToast("Home could not load: " + errText)
    end if
end sub

sub HandleSearchResult(status as Integer, data as Dynamic, netError as String)
    if status = 401 then
        ExpireSession("Your session ended. Sign in again.")
        return
    end if
    if status = 200 and type(data) = "roAssociativeArray" then
        songs = data.songs
        if type(songs) = "roArray" then
            m.searchTracks = songs
        else
            m.searchTracks = []
        end if
        m.searchError = ""
    else
        m.searchTracks = invalid
        m.searchError = ErrorFromResponse(status, data, netError, "Search failed")
        ShowToast("Search failed: " + m.searchError)
    end if
    if m.screen = "search" then
        ShowSearch(-2, 0)
    else
        m.loadingLabel.visible = false
    end if
end sub

sub RunSearch(query as String)
    m.searchQuery = query
    m.searchTracks = invalid
    m.searchError = ""
    if m.screen <> "search" then ShowSearch(1, 0)
    m.loadingLabel.text = "Searching YouTube Music for " + Ellipsize(query, 40) + "..."
    m.loadingLabel.visible = true
    RequestJSON("search", "GET", BuildSearchPath(query), "")
    body = {query: query}
    RequestJSON("recentSearch", "POST", "/api/search/recent", JsonEncode(body))
end sub

sub HandleDetailResult(kind as String, id as String, status as Integer, data as Dynamic, netError as String)
    if status = 401 then
        ExpireSession("Your session ended. Sign in again.")
        return
    end if
    key = kind + "|" + id
    if status = 200 and type(data) = "roAssociativeArray" then
        m.detailCache[key] = data
        if m.screen = "detail" and m.detailKey = key then RenderDetail(data, kind, m.detailFocusRow, m.detailFocusCol)
        return
    end if
    if m.screen = "detail" and m.detailKey = key then
        errText = ErrorFromResponse(status, data, netError, "Could not load this page")
        m.loadingLabel.visible = false
        ShowMainChrome()
        SetHeader("Could not load", "")
        SetMessage("")
        BeginRows()
        AddNavRow()
        AddEmptyDetailRow(errText)
        ApplyRows(0, 0)
        ShowToast(errText)
    end if
end sub

sub PlayQueue(tracks as Object, startIndex as Integer, source as Object)
    if type(tracks) <> "roArray" or tracks.Count() = 0 then
        ShowToast("This has no playable songs yet.")
        return
    end if
    playable = BuildPlayableQueue(tracks, m.dislikedIds, startIndex)
    if playable.blocked then
        ShowToast("This song is in Disliked Songs. Remove the dislike first.")
        return
    end if
    if playable.tracks.Count() = 0 then
        ShowToast("No playable songs here. All of them are disliked.")
        return
    end if
    m.queue = playable.tracks
    m.queueIndex = playable.start
    m.queueOrder = MakeOrderWithFirst(m.queue.Count(), m.shuffle, m.queueIndex)
    if type(source) = "roAssociativeArray" then
        m.source = source
    else
        info = TrackFromValue(m.queue[m.queueIndex])
        m.source = {type: "track", id: info.id, title: info.title}
    end if
    StartTrack(m.queueIndex, 0)
end sub

sub StartTrack(index as Integer, startAt as Dynamic)
    if index < 0 or index >= m.queue.Count() then return
    track = m.queue[index]
    info = TrackFromValue(track)
    if info.id = "" then
        ShowToast("This song is missing its video id.")
        return
    end if
    if FindOrderPosition(m.queueOrder, index) < 0 then m.queueOrder = MakeOrderWithFirst(m.queue.Count(), m.shuffle, index)
    m.queueIndex = index
    startPos = SafeFloat(startAt)
    if startPos < 0 then startPos = 0
    m.position = startPos
    m.pendingSeek = startPos
    m.duration = info.duration
    m.loaded = true
    m.audioError = ""
    m.audioState = "loading"
    content = CreateObject("roSGNode", "ContentNode")
    content.url = BuildApiUrl(m.serverUrl, BuildStreamPath(info.id))
    content.streamFormat = "mp4"
    content.title = info.title
    m.audio.content = content
    m.audio.control = "play"
    RecordRecent(track)
    RefreshPlayerUI()
    PersistState()
end sub

sub RecordRecent(track as Object)
    if m.token = "" then return
    body = {track: track, context: m.source}
    RequestJSON("recent", "POST", "/api/library/recent", JsonEncode(body))
end sub

sub PersistState()
    if m.token = "" or m.savePending then return
    if m.screen = "boot" or m.screen = "connect" or m.screen = "login" then return
    snap = StateSnapshot(m.queue, m.queueIndex, m.queueOrder, m.shuffle, m.repeatMode, m.source, m.position, 0.8)
    m.savePending = true
    RequestJSON("stateSave", "POST", "/api/state", JsonEncode(snap))
end sub

sub PlaybackPlay()
    if m.queue.Count() = 0 then
        ShowToast("Nothing is queued. Pick a song to play.")
        return
    end if
    if m.queueIndex < 0 or m.queueIndex >= m.queue.Count() then
        if m.queueOrder.Count() > 0 then
            m.queueIndex = SafeInt(m.queueOrder[0])
        else
            m.queueIndex = 0
        end if
        StartTrack(m.queueIndex, 0)
        return
    end if
    if m.loaded and (m.audioState = "playing" or m.audioState = "buffering" or m.audioState = "loading") then return
    if not m.loaded or m.audioState = "error" or m.audioState = "finished" or m.audioState = "stopped" or m.audioState = "none" then
        startAt = m.position
        if m.audioState = "error" or m.audioState = "finished" or m.audioState = "stopped" then startAt = 0
        StartTrack(m.queueIndex, startAt)
        return
    end if
    m.audio.control = "play"
    RefreshPlayerUI()
end sub

sub PlaybackPause()
    if m.loaded and (m.audioState = "playing" or m.audioState = "buffering" or m.audioState = "loading") then
        m.audio.control = "pause"
        m.audioState = "paused"
        RefreshPlayerUI()
        PersistState()
    end if
end sub

sub TogglePlayPause()
    if m.loaded and (m.audioState = "playing" or m.audioState = "buffering" or m.audioState = "loading") then
        PlaybackPause()
    else
        PlaybackPlay()
    end if
end sub

sub NextTrack(userInitiated as Boolean)
    if m.queue.Count() = 0 then
        ShowToast("Nothing is queued.")
        return
    end if
    if m.repeatMode = "one" and not userInitiated then
        m.audio.seek = 0
        m.position = 0
        m.pendingSeek = 0
        m.audio.control = "play"
        return
    end if
    wrap = (m.repeatMode = "all")
    nextIndex = NextIndexInOrder(m.queueIndex, m.queueOrder, wrap)
    if nextIndex < 0 then
        ShowToast("End of queue.")
        return
    end if
    StartTrack(nextIndex, 0)
end sub

sub PreviousTrack()
    if m.queue.Count() = 0 or m.queueIndex < 0 then return
    if m.position > 3 then
        m.audio.seek = 0
        m.position = 0
        m.pendingSeek = 0
        RefreshPlayerUI()
        PersistState()
        return
    end if
    wrap = (m.repeatMode = "all")
    prevIndex = PrevIndexInOrder(m.queueIndex, m.queueOrder, wrap)
    if prevIndex < 0 then prevIndex = m.queueIndex
    StartTrack(prevIndex, 0)
end sub

sub SeekBy(delta as Dynamic)
    if m.queue.Count() = 0 or m.queueIndex < 0 then return
    target = m.position + delta
    if target < 0 then target = 0
    if m.duration > 0 and target > m.duration then target = m.duration
    if not m.loaded then
        m.position = target
        m.pendingSeek = target
        RefreshPlayerUI()
        return
    end if
    m.audio.seek = target
    m.position = target
    m.pendingSeek = 0
    RefreshPlayerUI()
    PersistState()
end sub

sub ToggleShuffle()
    m.shuffle = not m.shuffle
    if m.queue.Count() > 0 then
        if m.shuffle then
            m.queueOrder = MakeOrderWithFirst(m.queue.Count(), true, m.queueIndex)
        else
            m.queueOrder = MakeOrder(m.queue.Count(), false)
        end if
    end if
    if m.shuffle then
        ShowToast("Shuffle on")
    else
        ShowToast("Shuffle off")
    end if
    RefreshPlayerUI()
    PersistState()
end sub

sub CycleRepeat()
    if m.repeatMode = "off" then
        m.repeatMode = "all"
    else if m.repeatMode = "all" then
        m.repeatMode = "one"
    else
        m.repeatMode = "off"
    end if
    ShowToast("Repeat " + m.repeatMode)
    RefreshPlayerUI()
    PersistState()
end sub

sub HandleTrackFinished()
    if m.repeatMode = "one" and m.queue.Count() > 0 then
        m.audio.seek = 0
        m.position = 0
        m.pendingSeek = 0
        m.audio.control = "play"
        RefreshPlayerUI()
        return
    end if
    wrap = (m.repeatMode = "all")
    nextIndex = NextIndexInOrder(m.queueIndex, m.queueOrder, wrap)
    if nextIndex >= 0 then
        StartTrack(nextIndex, 0)
    else
        m.position = 0
        m.pendingSeek = 0
        m.audioState = "finished"
        RefreshPlayerUI()
        PersistState()
    end if
end sub

sub OnAudioState(evt as Object)
    state = SafeString(evt.getData())
    m.audioState = state
    if state = "playing" then
        m.audioError = ""
        if m.pendingSeek > 0 then
            target = m.pendingSeek
            m.pendingSeek = 0
            m.audio.seek = target
            m.position = target
        end if
        RefreshPlayerUI()
    else if state = "buffering" or state = "loading" then
        RefreshPlayerUI()
    else if state = "paused" then
        RefreshPlayerUI()
        PersistState()
    else if state = "finished" then
        HandleTrackFinished()
    else if state = "error" then
        message = SafeString(m.audio.errorMsg)
        if message = "" then message = "Could not play this song."
        m.audioError = message
        ShowToast("Playback error: " + message)
        RefreshPlayerUI()
        PersistState()
    else
        RefreshPlayerUI()
    end if
end sub

sub OnTick()
    if m.refocusTicks > 0 then
        m.refocusTicks = m.refocusTicks - 1
        if m.refocusTicks = 0 and m.keyboardDialog = invalid then
            if m.screen = "nowplaying" then
                m.npControls.setFocus(true)
            else if m.contentList.visible then
                m.contentList.setFocus(true)
            end if
        end if
    end if
    if m.toastTicks > 0 then
        m.toastTicks = m.toastTicks - 1
        if m.toastTicks = 0 then
            m.toastLabel.visible = false
            m.toastBg.visible = false
        end if
    end if
    if m.loaded then
        audioPos = SafeFloat(m.audio.position)
        if audioPos >= 0 then m.position = audioPos
        dur = SafeFloat(m.audio.duration)
        if dur > 0 then m.duration = dur
    end if
    if m.screen = "nowplaying" then
        UpdateNowPlayingUI()
    else
        UpdateMiniBar()
    end if
    if m.audioState = "playing" then
        m.saveTicks = m.saveTicks + 1
        if m.saveTicks >= 10 then
            m.saveTicks = 0
            PersistState()
        end if
    else
        m.saveTicks = 0
    end if
end sub

function onKeyEvent(key as String, press as Boolean) as Boolean
    if not press then return false
    if m.keyboardDialog <> invalid then return false
    if key = "back" then return NavigateBack()
    if key = "play" or key = "playonly" then
        TogglePlayPause()
        return true
    end if
    if key = "pause" then
        PlaybackPause()
        return true
    end if
    if key = "rewind" then
        SeekBy(-10)
        return true
    end if
    if key = "fastforward" then
        SeekBy(10)
        return true
    end if
    if key = "info" or key = "options" then
        if m.token <> "" and m.screen <> "nowplaying" and m.screen <> "connect" and m.screen <> "login" and m.screen <> "boot" then
            PushCurrent()
            ShowNowPlaying(m.npFocus)
            return true
        end if
    end if
    return false
end function
