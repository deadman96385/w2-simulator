"""Session controls for the watch's single private desktop display."""
from w2_apps import applications
from w2_art import BLUE, CARD, GOLD, INK, MINT, PINK, SOFT, face
from w2_text import measured_lines


class ToolPages:
    def init_tools(self):
        self.tool_error = None
        self.tool_name_page = 0
        self.refresh_tools()

    def refresh_tools(self):
        self.apps = applications(self.native.width) if self.registry.supports('x11') else []
        labels = ('xcalc', 'xterm', 'nano', 'htop', 'dillo', 'xclock', 'alsamixer')
        self.tools = [(labels[i] if i < len(labels) else app.name, app.icon, app)
                      for i, app in enumerate(self.apps)]
        self.tool_page = min(self.tool_page, max(0, (len(self.tools)-1)//6))

    @property
    def client_visible(self):
        return self.page == 'app' and not (self.dimmed or self.concealed or self.link.find.ringing)

    def open_client(self, entry):
        if not self.registry.supports('x11'):
            self.inbox.post('Apps', 'X11 disabled')
            return
        if self.native.app:
            if self.native.app == entry:
                self.go('app')
            else:
                # Do not switch or close an editor with unsaved work.
                self.push('toolsession')
            return
        self.return_to = self.page
        try:
            self.native.launch(entry)
        except Exception as exc:
            self.client_failed(entry, exc, True)
        else:
            self.go('app')

    def client_failed(self, entry, exc, foreground):
        self.native.close()
        if entry.icon == 'pdf':
            if foreground:
                self.go(self.return_to)
            self.inbox.post('Reader', 'Cannot read document', 'Check the file and try again')
            return
        # Never copy command arguments, document paths or display errors to the inbox.
        reason = ('Program missing' if isinstance(exc, FileNotFoundError) else
                  'Permission denied' if isinstance(exc, PermissionError) else
                  'Display timed out' if isinstance(exc, TimeoutError) else 'Client stopped')
        if foreground or self.page in ('toolsession', 'toolclose'):
            if self.page in ('toolsession', 'toolclose'):
                self.return_to = self.tool_origin()
            self.tool_error = entry, reason
            self.go('toolfailure')
        else:
            self.inbox.post('Tools', reason, 'Reopen the tool to try again')

    def poll_client(self, now):
        entry = self.native.app
        if not entry:
            return
        in_reader = (self.page in ('docpages', 'docmarks') or
                     self.page == 'editor' and self.parents.get('editor') == 'docpages')
        foreground = self.page == 'app' or in_reader
        try:
            previous = self.native.reader_position
            self.dirty |= self.native.poll(now, self.client_visible)
            if previous != self.native.reader_position and self.native.frame is not None:
                self.document_changed(previous)
            if not self.native.app:
                if foreground:
                    self.go(self.return_to)
                elif self.page in ('toolsession', 'toolclose'):
                    self.go(self.tool_origin())
        except Exception as exc:
            self.client_failed(entry, exc, foreground)

    def tool_origin(self):
        return self.parents.get('toolsession', 'tools')

    def tool_title(self, app, y, size):
        width = 344 if self.panel.square else 278
        if face(size).getlength(app.name) <= width:
            self.text(200, y, app.name, size, width=width)
            return
        size = 20 if self.opts['large'] else 18
        lines = [s for _, s in measured_lines(app.name, width-36, face(size).getlength)]
        pages = (len(lines)+1)//2
        start = self.tool_name_page % pages * 2
        for i, line in enumerate(lines[start:start+2]):
            self.text(200, y-12+i*24, line, size, width=width-28)
        if pages > 1:
            def advance():
                self.tool_name_page = (self.tool_name_page+1) % pages
            self.text(200+width//2-6, y, '›', 22, BLUE)
            self.button((200-width//2, y-25, 200+width//2, y+25), advance, 'More of name', app.name)

    def draw_tools(self, now):
        self.draw_launcher(now)
        running = self.native.app
        self.icon(self.panel.action_x, 75, 'play' if running else 'grid', MINT if running else BLUE,
                  lambda: self.push('toolsession'), 23, title='Running tool' if running else 'Tool options')

    def draw_toolsession(self, now):
        app = self.native.app
        if not app:
            self.header('Tools')
            self.text(200, 149, 'No running tool', 20, SOFT)

            def refresh():
                self.refresh_tools()
                self.tool_page = 0
                self.back()
            self.row_chip(219, 252, 'Reload tools', refresh, MINT, INK, 54)
            self.row_chip(287, 230, 'Hardware tools', lambda: self.push('labs'), CARD, BLUE, 50)
            return
        self.header('Session')
        self.tool_title(app, 138, 24)
        self.text(200, 180, 'Hidden · running' if self.native.frame else 'Opening…', 18, MINT, width=302)
        self.text(200, 215, 'Close before switching', 16, SOFT, width=302)

        def resume():
            if self.native.app is app:
                self.go('app')
        self.row_chip(264, 238, 'Resume', resume, MINT, INK, 50)
        self.row_chip(325, 194, 'Close tool', lambda: self.push('toolclose'), CARD, PINK, 46, 17)

    def draw_toolclose(self, now):
        app = self.native.app
        self.header('Close tool?')
        if not app:
            self.text(200, 180, 'Tool ended', 20, SOFT)
            return
        self.tool_title(app, 144, 23)
        self.text(200, 192, 'Unsaved changes will be lost', 17, GOLD, width=320)

        def close():
            if self.native.app is app:
                self.native.close()
                self.go(self.tool_origin())
        self.row_chip(247, 223, 'Close tool', close, PINK, INK, 50)
        self.row_chip(312, 188, 'Cancel', self.back, height=46)

    def draw_toolfailure(self, now):
        self.header('Tool failed')
        if not self.tool_error:
            self.text(200, 180, 'Reopen Tools', 20, SOFT)
            return
        app, reason = self.tool_error
        self.tool_title(app, 138, 23)
        self.text(200, 183, reason, 19, GOLD, width=300)

        def retry():
            self.go(self.return_to)
            self.open_client(app)
        self.row_chip(246, 220, 'Retry', retry, MINT, INK, 52)
        self.row_chip(311, 192, 'Back', self.back, height=46)
