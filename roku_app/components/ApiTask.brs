' Runs one HTTP request on a Task thread so the UI never freezes.

sub Init()
    m.top.functionName = "RunRequest"
end sub

sub RunRequest()
    method = m.top.method
    if method = "" then method = "GET"
    url = m.top.url
    body = m.top.body
    token = m.top.sessionToken
    timeoutSeconds = m.top.timeoutSeconds
    if timeoutSeconds <= 0 then timeoutSeconds = 30

    transfer = CreateObject("roUrlTransfer")
    transfer.SetUrl(url)
    transfer.SetRequest(method)
    transfer.AddHeader("Accept", "application/json")
    if token <> "" then
        transfer.AddHeader("X-Musify-Session", token)
    end if
    if body <> "" then
        transfer.AddHeader("Content-Type", "application/json")
    end if

    port = CreateObject("roMessagePort")
    transfer.SetMessagePort(port)

    started = false
    if method = "GET" or method = "HEAD" then
        started = transfer.AsyncGetToString()
    else
        started = transfer.AsyncPostFromString(body)
    end if

    if not started then
        m.top.errorMessage = "Could not start the network request."
        m.top.done = true
        return
    end if

    timer = CreateObject("roTimespan")
    timer.Mark()
    event = invalid
    timeoutMs = timeoutSeconds * 1000
    while event = invalid
        msg = wait(200, port)
        if type(msg) = "roUrlEvent" then
            event = msg
        else if timer.TotalMilliseconds() > timeoutMs then
            transfer.AsyncCancel()
            m.top.errorMessage = "The server did not answer in time."
            m.top.statusCode = 0
            m.top.done = true
            return
        end if
    end while

    code = event.GetResponseCode()
    m.top.statusCode = code
    if code <= 0 then
        reason = event.GetFailureReason()
        if reason = invalid or reason = "" then
            reason = "Could not reach the Musify server."
        end if
        m.top.errorMessage = reason
        m.top.done = true
        return
    end if

    responseText = event.GetString()
    if responseText = invalid then responseText = ""
    m.top.responseText = responseText

    headerLines = ""
    headers = event.GetResponseHeaders()
    if type(headers) = "roAssociativeArray" then
        for each name in headers.Keys()
            value = headers[name]
            if type(value) = "roArray" then
                for each entry in value
                    headerLines = headerLines + LCase(SafeString(name)) + ": " + SafeString(entry) + Chr(10)
                end for
            else
                headerLines = headerLines + LCase(SafeString(name)) + ": " + SafeString(value) + Chr(10)
            end if
        end for
    end if
    m.top.responseHeaders = headerLines
    m.top.done = true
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
