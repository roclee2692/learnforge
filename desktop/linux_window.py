"""Linux system GTK 3 / WebKitGTK 4.1 window. No Python GUI package required."""
import ctypes as c
import sys
from pathlib import Path
from app import serve, check

P, I, S = c.c_void_p, c.c_int, c.c_char_p


def bind(lib, name, result, *args):
    fn=getattr(lib,name)
    fn.argtypes=args
    fn.restype=result
    return fn


def main():
    if '--window-check' in sys.argv:
        sys.exit('--window-check is not supported by linux_window.py (refusing to mount ~/LearnForge-3.1-RC); use --check instead.')
    if '--check' in sys.argv:
        check()
        return
    try:
        gtk=c.CDLL('libgtk-3.so.0')
        obj=c.CDLL('libgobject-2.0.so.0')
        kit=c.CDLL('libwebkit2gtk-4.1.so.0')
    except OSError:
        sys.exit('LearnForge requires GTK 3 and WebKitGTK 4.1 (Ubuntu: libgtk-3-0t64 libwebkit2gtk-4.1-0).')
    if not bind(gtk,'gtk_init_check',I,P,P)(None,None):
        sys.exit('A Linux graphical desktop is required.')
    window=bind(gtk,'gtk_window_new',P,I)(0)
    bind(gtk,'gtk_window_set_default_size',None,P,I,I)(window,1160,800)
    bind(gtk,'gtk_window_set_title',None,P,S)(window,b'LearnForge')
    icon=Path(__file__).with_name('LearnForge.svg')
    bind(gtk,'gtk_window_set_icon_from_file',I,P,S,P)(window,bytes(icon),None)
    ctx=bind(kit,'webkit_web_context_new_ephemeral',P)()
    view=bind(kit,'webkit_web_view_new_with_context',P,P)(ctx)
    bind(obj,'g_object_unref',None,P)(ctx)
    bind(gtk,'gtk_container_add',None,P,P)(window,view)
    quit_loop=bind(gtk,'gtk_main_quit',None)
    @c.CFUNCTYPE(None,P,P)
    def closed(widget,data):
        quit_loop()
    bind(obj,'g_signal_connect_data',c.c_ulong,P,S,P,P,P,I)(window,b'destroy',closed,None,None,0)
    with serve(Path.home()/'LearnForge-3.1-RC') as (base,entry):
        bind(kit,'webkit_web_view_load_uri',None,P,S)(view,(base+entry).encode())
        bind(gtk,'gtk_widget_show_all',None,P)(window)
        bind(gtk,'gtk_main',None)()


if __name__=='__main__':
    main()
