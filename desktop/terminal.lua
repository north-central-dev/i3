-- in3t: Neovim owns the UI, tmux owns persistence, Unix owns identities.
local api, fn = vim.api, vim.fn
local reloading = vim.env.IN3_TUI == nil and _G.In3 ~= nil
local config = vim.env.IN3_TUI and vim.json.decode(vim.env.IN3_TUI)
  or {home=fn.expand('~'), contexts=assert(_G.In3, 'No active in3t session').contexts,
      initial=vim.t.in3_context}
vim.env.IN3_TUI = nil
vim.g.mapleader = ' '
vim.o.laststatus = 3
vim.o.showtabline = 2
vim.o.showmode = false
vim.o.number = false
vim.o.relativenumber = false
vim.o.signcolumn = 'no'
vim.o.mouse = 'a'
vim.o.termguicolors = vim.env.TERM ~= 'linux'
vim.o.fillchars = 'vert:│,eob: '
vim.o.splitright = true
vim.o.splitbelow = true
vim.o.hidden = true
vim.o.timeoutlen = 800
local colors = {
  Normal = {fg='#bcbcbc', bg='#171717', ctermfg=7, ctermbg=0},
  NormalFloat = {fg='#bcbcbc', bg='#222222', ctermfg=7, ctermbg=0},
  WinSeparator = {fg='#444444', bg='#171717', ctermfg=8, ctermbg=0},
  StatusLine = {fg='#cccccc', bg='#303030', ctermfg=7, ctermbg=8},
  TabLine = {fg='#888888', bg='#222222', ctermfg=7, ctermbg=0},
  TabLineSel = {fg='#eeeeee', bg='#303030', bold=true, ctermfg=15, ctermbg=8},
  TabLineFill = {bg='#222222', ctermbg=0},
  In3Title = {fg='#eeeeee', bold=true, ctermfg=15},
  In3Muted = {fg='#888888', ctermfg=7},
  In3Active = {fg='#eeeeee', bg='#404040', bold=true, ctermfg=0, ctermbg=7},
}
for group, value in pairs(colors) do api.nvim_set_hl(0, group, value) end
local tabs, sidebars, selected = {}, {}, 1
if reloading then
  -- Refresh only our navigation buffers. Terminal jobs and tabs remain intact.
  vim.cmd.stopinsert()
  for _, tab in ipairs(api.nvim_list_tabpages()) do
    local ok, id = pcall(api.nvim_tabpage_get_var, tab, 'in3_context')
    if ok then
      tabs[id] = tab
      for _, win in ipairs(api.nvim_tabpage_list_wins(tab)) do
        local buf = api.nvim_win_get_buf(win)
        local heading = api.nvim_buf_get_lines(buf, 0, 3, false)
        if vim.bo[buf].buftype == 'nofile' and heading[2] == '  in3t'
          and #api.nvim_tabpage_list_wins(tab) > 1 then api.nvim_win_close(win, true) end
      end
    end
  end
end
local drawing = false
local namespace = api.nvim_create_namespace('in3t')
local function context()
  return vim.t.in3_context or 'HOST'
end
local function terminal_count(id)
  local tab = tabs[id]
  if not tab or not api.nvim_tabpage_is_valid(tab) then return 0 end
  local n = 0
  for _, win in ipairs(api.nvim_tabpage_list_wins(tab)) do
    if vim.bo[api.nvim_win_get_buf(win)].buftype == 'terminal' then n = n + 1 end
  end
  return n
end
local function draw()
  if drawing then return end
  drawing = true
  local lines = {'', '  in3t', '  CONTEXTS  [F2]', ''}
  for _, ctx in ipairs(config.contexts) do
    local n = terminal_count(ctx.id)
    table.insert(lines, ('  %s %s'):format(ctx.id == context() and '•' or ' ', ctx.name))
    table.insert(lines, ('    %s'):format(ctx.user))
    table.insert(lines, n > 0 and ('    %d %s'):format(n, n == 1 and 'terminal' or 'terminals') or '    not open')
    table.insert(lines, '')
  end
  local tabnames = {'%#TabLineFill# in3t  '}
  for _, ctx in ipairs(config.contexts) do
    if tabs[ctx.id] and api.nvim_tabpage_is_valid(tabs[ctx.id]) then
      table.insert(tabnames, (ctx.id == context() and '%#TabLineSel#' or '%#TabLine#') .. ' ' .. ctx.name:gsub('%%', '%%%%') .. ' ')
    end
  end
  vim.o.tabline = table.concat(tabnames) .. '%#TabLineFill#%='
  for tab, entry in pairs(sidebars) do
    if api.nvim_buf_is_valid(entry.buf) then
      vim.bo[entry.buf].modifiable = true
      api.nvim_buf_set_lines(entry.buf, 0, -1, false, lines)
      vim.bo[entry.buf].modifiable = false
      api.nvim_buf_clear_namespace(entry.buf, namespace, 0, -1)
      api.nvim_buf_add_highlight(entry.buf, namespace, 'In3Title', 1, 0, -1)
      api.nvim_buf_add_highlight(entry.buf, namespace, 'In3Muted', 2, 0, -1)
      local active = (selected - 1) * 4 + 4
      api.nvim_buf_add_highlight(entry.buf, namespace, 'In3Active', active, 0, -1)
      if tab == api.nvim_get_current_tabpage() and api.nvim_win_is_valid(entry.win) then
        api.nvim_win_set_cursor(entry.win, {active + 1, 0})
      end
    end
  end
  drawing = false
end
local function detach()
  local session = fn.system({'tmux', 'display-message', '-p', '#{session_name}'}):gsub('%s+$', '')
  local clients = fn.systemlist({'tmux', 'list-clients', '-t', session, '-F', '#{client_name}'})
  if #clients > 1 then
    vim.notify('Multiple clients connected. Press F10 to detach this client only.')
    return
  end
  fn.system({'tmux', 'detach-client'})
end
local function help()
  local text = {
    'in3t · shortcuts', '',
    'TERMINAL: type normally. Space and Ctrl go to the application.',
    'Esc Esc          switch to NAVIGATION',
    'h/j/k/l          move focus in NAVIGATION',
    'Selector: j/k choose, l/Enter open, h back',
    'F2               contexts from any mode',
    'F10              detach and keep shells running',
    'Ctrl+\\, Ctrl+n   switch to NAVIGATION (optional)',
    'i                resume typing in the terminal', '',
    'In NAVIGATION, press Space then:',
    'c                contexts (j/k, Enter)',
    'v / s            split side by side / top and bottom',
    'h / j / k / l    move focus',
    'z                zoom/restore terminal',
    'q                detach and keep terminals running',
    '?                this help', '',
    'Ctrl+w h/j/k/l   native Neovim navigation',
    'Escape or q       close this help',
  }
  local buf = api.nvim_create_buf(false, true)
  api.nvim_buf_set_lines(buf, 0, -1, false, text)
  local width = math.max(20, math.min(64, vim.o.columns - 4))
  local height = math.max(4, math.min(#text, vim.o.lines - 6))
  local win = api.nvim_open_win(buf, true, {relative='editor', width=width, height=height,
    row=math.max(0, math.floor((vim.o.lines - height) / 2) - 1),
    col=math.max(0, math.floor((vim.o.columns - width) / 2)), border='single'})
  for _, key in ipairs({'q', '<Esc>'}) do
    vim.keymap.set('n', key, function() if api.nvim_win_is_valid(win) then api.nvim_win_close(win, true) end end,
      {buffer=buf, nowait=true})
  end
end
local function terminal_keys(buf)
  vim.keymap.set('t', '<Esc><Esc>', '<C-\\><C-n>', {buffer=buf})
  -- A fast double Escape can be decoded as Alt+Escape by the TTY transport.
  vim.keymap.set('t', '<M-Esc>', '<C-\\><C-n>', {buffer=buf})
  for _, key in ipairs({'h', 'j', 'k', 'l'}) do
    vim.keymap.set('n', key, '<C-w>' .. key, {buffer=buf})
  end
  vim.keymap.set('n', '<CR>', 'i', {buffer=buf})
end
local function open_terminal(ctx)
  fn.termopen(ctx.command, {cwd=config.home})
  vim.bo.bufhidden = 'hide'
  terminal_keys(api.nvim_get_current_buf())
end
local function focus_terminal()
  if vim.bo.buftype == 'terminal' then return true end
  for _, win in ipairs(api.nvim_tabpage_list_wins(0)) do
    if vim.bo[api.nvim_win_get_buf(win)].buftype == 'terminal' then
      api.nvim_set_current_win(win)
      return true
    end
  end
  return false
end
local open_context
local function sidebar()
  local tab = api.nvim_get_current_tabpage()
  local entry = sidebars[tab]
  if not entry or not api.nvim_win_is_valid(entry.win) then
    vim.cmd('topleft 28vnew')
    local buf, win = api.nvim_get_current_buf(), api.nvim_get_current_win()
    entry = {buf=buf, win=win}
    sidebars[tab] = entry
    vim.bo[buf].buftype = 'nofile'
    vim.bo[buf].bufhidden = 'wipe'
    vim.bo[buf].swapfile = false
    vim.bo[buf].modifiable = false
    vim.wo[win].winfixwidth = true
    vim.wo[win].wrap = false
    vim.wo[win].cursorline = false
    api.nvim_create_autocmd('CursorMoved', {buffer=buf, callback=function()
      if drawing or api.nvim_get_current_buf() ~= buf then return end
      local row = api.nvim_win_get_cursor(0)[1]
      local index = math.max(1, math.min(#config.contexts, math.floor((row - 5) / 4) + 1))
      if selected ~= index then selected = index; draw() end
    end})
    for _, item in ipairs({{'j', 1}, {'<Down>', 1}, {'k', -1}, {'<Up>', -1}}) do
      vim.keymap.set('n', item[1], function()
        selected = ((selected - 1 + item[2]) % #config.contexts) + 1
        draw()
      end, {buffer=buf, nowait=true})
    end
    vim.keymap.set('n', '<CR>', function() open_context(config.contexts[selected]) end, {buffer=buf})
    vim.keymap.set('n', 'l', function() open_context(config.contexts[selected]) end, {buffer=buf})
    vim.keymap.set('n', 'h', focus_terminal, {buffer=buf})
    vim.keymap.set('n', 'q', focus_terminal, {buffer=buf})
    vim.keymap.set('n', '?', help, {buffer=buf})
    vim.keymap.set('n', '<Esc>', focus_terminal, {buffer=buf})
  end
  api.nvim_set_current_win(entry.win)
  draw()
end
open_context = function(ctx, typing)
  local tab = tabs[ctx.id]
  if tab and api.nvim_tabpage_is_valid(tab) then
    api.nvim_set_current_tabpage(tab)
  else
    if next(tabs) then vim.cmd.tabnew() end
    tabs[ctx.id] = api.nvim_get_current_tabpage()
    vim.t.in3_context = ctx.id
    open_terminal(ctx)
  end
  for i, item in ipairs(config.contexts) do if item.id == ctx.id then selected = i end end
  sidebar()
  if typing ~= false then
    focus_terminal()
    vim.schedule(function()
      if vim.bo.buftype == 'terminal' then vim.cmd.startinsert() end
    end)
  end
end
local function split(vertical)
  if not focus_terminal() then return end
  local ctx
  for _, item in ipairs(config.contexts) do if item.id == context() then ctx = item end end
  vim.cmd(vertical and 'vnew' or 'new')
  open_terminal(ctx)
  draw()
  vim.schedule(function() if vim.bo.buftype == 'terminal' then vim.cmd.startinsert() end end)
end
vim.keymap.set('n', '<leader>c', sidebar)
vim.keymap.set('n', '<leader>v', function() split(true) end)
vim.keymap.set('n', '<leader>s', function() split(false) end)
vim.keymap.set('n', '<leader>q', detach)
vim.keymap.set('n', '<leader>?', help)
vim.keymap.set({'n', 't'}, '<F1>', help)
vim.keymap.set({'n', 't'}, '<F2>', function()
  vim.cmd.stopinsert()
  vim.schedule(sidebar)
end)
vim.keymap.set({'n', 't'}, '<F10>', detach)
for _, key in ipairs({'h', 'j', 'k', 'l'}) do
  vim.keymap.set('n', '<leader>' .. key, '<C-w>' .. key)
end
for key, command in pairs({H='vertical resize -2', L='vertical resize +2',
                          J='resize +2', K='resize -2'}) do
  vim.keymap.set('n', '<leader>' .. key, function() vim.cmd(command) end)
end
local zoomed = false
vim.keymap.set('n', '<leader>z', function()
  if not focus_terminal() then return end
  if zoomed then vim.cmd('wincmd =') else vim.cmd('wincmd |'); vim.cmd('wincmd _') end
  zoomed = not zoomed
end)
for key, command in pairs({n='tabnext', p='tabprevious'}) do
  vim.keymap.set('n', '<leader>' .. key, function()
    vim.cmd(command)
    for i, ctx in ipairs(config.contexts) do if ctx.id == context() then selected = i end end
    draw()
  end)
end
-- Escape belongs to programs inside terminals. Keep the native Neovim escape.
api.nvim_create_autocmd({'ModeChanged', 'WinEnter', 'TabEnter'}, {
  group=api.nvim_create_augroup('in3t-ui', {clear=true}), callback=function()
  local typing = api.nvim_get_mode().mode:sub(1, 1) == 't'
  vim.o.statusline = ' in3t  ' .. (typing and 'TERMINAL' or 'NAVIGATION')
    .. '  |  ' .. context() .. '  %=%#StatusLine# '
    .. (typing and 'Esc Esc navigate | F1 help ' or 'hjkl focus | i type | Space ? help | Space q detach ')
end})
api.nvim_create_user_command('In3Detach', detach, {})
-- Expose a small test interface; it does not change privileges or authentication.
_G.In3 = {open=open_context, split=split, contexts=config.contexts, sidebar=sidebar,
         selected=function() return selected end}
for _, buf in ipairs(api.nvim_list_bufs()) do
  if vim.bo[buf].buftype == 'terminal' then terminal_keys(buf) end
end
local initial = config.contexts[1]
for _, ctx in ipairs(config.contexts) do if ctx.id == config.initial then initial = ctx end end
open_context(initial, false)
