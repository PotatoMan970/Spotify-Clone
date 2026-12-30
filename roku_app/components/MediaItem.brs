' One focusable card or text tile for the main RowList.

sub Init()
    m.focusBg = m.top.findNode("focusBg")
    m.cardGroup = m.top.findNode("cardGroup")
    m.tileGroup = m.top.findNode("tileGroup")
    m.artBg = m.top.findNode("artBg")
    m.artInitial = m.top.findNode("artInitial")
    m.poster = m.top.findNode("poster")
    m.cardTitle = m.top.findNode("cardTitle")
    m.cardSub = m.top.findNode("cardSub")
    m.tileBg = m.top.findNode("tileBg")
    m.tileTitle = m.top.findNode("tileTitle")
    m.tileSub = m.top.findNode("tileSub")
    m.variant = "card"
end sub

function Ellipsize(text as String, maxChars as Integer) as String
    if Len(text) <= maxChars then return text
    if maxChars <= 3 then return Left(text, maxChars)
    return Left(text, maxChars - 3) + "..."
end function

function FirstLetter(text as String) as String
    clean = text.Trim()
    if clean = "" then return "M"
    return UCase(Left(clean, 1))
end function

sub OnContent()
    if m.cardGroup = invalid then return
    item = m.top.itemContent
    if item = invalid then return
    title = ""
    subtitle = ""
    thumb = ""
    variant = "card"
    if item.title <> invalid then title = SafeString(item.title)
    if item.subtitle <> invalid then subtitle = SafeString(item.subtitle)
    if item.thumbnail <> invalid then thumb = SafeString(item.thumbnail)
    if item.variant <> invalid then variant = SafeString(item.variant)
    if variant = "" then variant = "card"
    m.variant = variant
    if variant = "tile" then
        m.cardGroup.visible = false
        m.tileGroup.visible = true
        m.tileTitle.text = Ellipsize(title, 18)
        m.tileSub.text = Ellipsize(subtitle, 30)
    else
        m.tileGroup.visible = false
        m.cardGroup.visible = true
        m.cardTitle.text = Ellipsize(title, 24)
        m.cardSub.text = Ellipsize(subtitle, 27)
        m.artInitial.text = FirstLetter(title)
        if thumb <> "" then
            m.poster.uri = thumb
            m.poster.visible = true
        else
            m.poster.uri = ""
            m.poster.visible = false
        end if
    end if
    OnSize()
    OnHasFocus()
end sub

sub OnSize()
    if m.tileGroup = invalid then return
    w = 0
    h = 0
    if m.top.width <> invalid then w = m.top.width
    if m.top.height <> invalid then h = m.top.height
    if w <= 0 then w = m.tileGroup.width
    if h <= 0 then h = m.tileGroup.height
    if w <= 0 then w = 188
    if h <= 0 then h = 84
    if m.variant = "tile" then
        m.tileGroup.width = w
        m.tileGroup.height = h
        m.tileBg.translation = [3, 3]
        m.tileBg.width = w - 6
        m.tileBg.height = h - 6
        m.tileTitle.width = w - 12
        m.tileTitle.translation = [6, Int(h / 2) - 34]
        m.tileSub.width = w - 12
        m.tileSub.translation = [6, Int(h / 2) - 4]
        m.focusBg.translation = [0, 0]
        m.focusBg.width = w
        m.focusBg.height = h
    else
        m.focusBg.translation = [0, 0]
        m.focusBg.width = 178
        m.focusBg.height = 178
    end if
end sub

sub OnFocus()
    OnHasFocus()
end sub

sub OnHasFocus()
    if m.focusBg = invalid then return
    focused = false
    if m.top.itemHasFocus <> invalid then focused = m.top.itemHasFocus
    m.focusBg.visible = focused
    if focused then
        if m.variant = "tile" then
            m.tileBg.color = "0x223249FF"
            m.tileTitle.color = "0xFFFFFFFF"
        else
            m.cardTitle.color = "0xFFFFFFFF"
        end if
    else
        if m.variant = "tile" then
            m.tileBg.color = "0x151C28FF"
            m.tileTitle.color = "0xE0E6EFFF"
        else
            m.cardTitle.color = "0xE8EDF4FF"
        end if
    end if
end sub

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
