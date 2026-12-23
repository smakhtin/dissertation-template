-- Put bibliography URLs on their own line and make bare URLs breakable.
-- Chicago author-date prints webpage citations as "Accessed Month Day, Year."
-- followed by the URL. Keep that access statement with the URL.

local function is_http_url(text)
  return type(text) == "string" and text:match("^[Hh][Tt][Tt][Pp][Ss]?://") ~= nil
end

local function split_bare_url(text)
  if not is_http_url(text) then
    return nil
  end

  local url = text:match("^(%S+)$")
  if not url then
    return nil
  end

  local core, trail = url:match("^(.-)([%.,;:]+)$")
  if core and is_http_url(core) then
    return core, trail
  end

  return url, ""
end

local function normalize_url(url)
  return (url:gsub("^(%a+)://", function(scheme)
    return scheme:lower() .. "://"
  end))
end

local function drop_trailing_space(inlines)
  if #inlines > 0 and inlines[#inlines].t == "Space" then
    table.remove(inlines)
  end
end

local function is_accessed_label(inline)
  return inline and inline.t == "Str" and inline.text == "Accessed"
end

local function take_accessed_prefix(out)
  -- Move a trailing "Accessed Month Day, Year." onto the URL line.
  local collected = {}
  while #out > 0 do
    local inline = out[#out]
    table.insert(collected, 1, inline)
    table.remove(out)
    if is_accessed_label(inline) then
      drop_trailing_space(out)
      return collected
    end
    if inline.t == "LineBreak" or inline.t == "SoftBreak" then
      break
    end
  end

  for _, inline in ipairs(collected) do
    table.insert(out, inline)
  end
  return nil
end

local rewrite_inlines

local function append_url(out, display, target)
  drop_trailing_space(out)
  local accessed = take_accessed_prefix(out)
  if #out > 0 then
    table.insert(out, pandoc.LineBreak())
  end
  if accessed then
    for _, inline in ipairs(accessed) do
      table.insert(out, inline)
    end
    table.insert(out, pandoc.Space())
  end
  table.insert(out, pandoc.Link({ pandoc.Str(display) }, target))
end

rewrite_inlines = function(inlines)
  local out = {}

  for _, inline in ipairs(inlines) do
    if inline.t == "Str" then
      local url, trail = split_bare_url(inline.text)
      if url then
        local normalized = normalize_url(url)
        append_url(out, normalized, normalized)
        if trail ~= "" then
          table.insert(out, pandoc.Str(trail))
        end
      else
        table.insert(out, inline)
      end
    elseif inline.t == "Link" and is_http_url(inline.target) then
      drop_trailing_space(out)
      local accessed = take_accessed_prefix(out)
      if #out > 0 then
        table.insert(out, pandoc.LineBreak())
      end
      if accessed then
        for _, item in ipairs(accessed) do
          table.insert(out, item)
        end
        table.insert(out, pandoc.Space())
      end
      table.insert(out, inline)
    elseif inline.content then
      inline.content = rewrite_inlines(inline.content)
      table.insert(out, inline)
    else
      table.insert(out, inline)
    end
  end

  return out
end

function Div(el)
  if not el.classes:includes("csl-entry") then
    return nil
  end

  return el:walk({
    Para = function(para)
      para.content = rewrite_inlines(para.content)
      return para
    end,
    Plain = function(plain)
      plain.content = rewrite_inlines(plain.content)
      return plain
    end,
  })
end
