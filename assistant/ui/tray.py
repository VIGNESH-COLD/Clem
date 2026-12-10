"""Windows tray callbacks queue commands for the GUI thread."""


def create_tray(name, events):
    import pystray
    from PIL import Image, ImageDraw

    image = Image.new('RGBA', (64, 64), '#244a75')
    draw = ImageDraw.Draw(image)
    draw.ellipse((12, 12, 52, 52), fill='#7dd3fc')
    draw.text((27, 25), 'C', fill='#123456')

    def action(kind):
        return lambda icon, item: events.put((kind, None))

    return pystray.Icon(name, image, name, menu=pystray.Menu(
        pystray.MenuItem('Open Clem', action('show'), default=True),
        pystray.MenuItem('Mute / unmute microphone', action('mute_mic')),
        pystray.MenuItem('Stop / disarm wake word', action('stop')),
        pystray.MenuItem('Quit', action('quit')),
    ))

def start_tray(icon, ready, closing, events):
    """Run the Windows tray loop with observable startup and shutdown."""
    import threading
    import logging

    def show(active):
        active.visible = True
        ready.set()
        if closing.is_set():
            active.stop()

    def run():
        try:
            icon.run(setup=show)
        except Exception as error:
            logging.getLogger("clem").warning("Tray startup failed (%s)", type(error).__name__)
        finally:
            ready.clear()
            if not closing.is_set():
                events.put(("tray_unavailable", None))

    threading.Thread(target=run, name="Clem tray", daemon=True).start()
