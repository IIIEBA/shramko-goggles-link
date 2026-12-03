"""User-facing streamer failures, independent of AppKit and diagnostic tracebacks."""


def failure_message(lines, code=None):
    text = '\n'.join(lines).lower()
    if 'virtual flight size limit' in text or 'encoded frames exceed' in text:
        return ('Video could not start',
                'The video could not fit this goggles connection after automatic adjustment. '
                'Try the test pattern or another window.\n\n'
                'On Goggles 2 / Integra, leave More > DJI Virtual Flight and open it again before retrying.')
    if 'not found (closed' in text or 'was the window closed' in text:
        return ('Choose another window',
                'The selected window was closed, minimised or moved to another desktop. '
                'Open it again or pick another window, then press Start.')
    if any(s in text for s in ('no frames within', 'screen recording', 'tcc', 'screen & system audio')):
        return ('Allow screen recording',
                'Allow Goggles or Python in System Settings > Privacy & Security > '
                'Screen & System Audio Recording, then quit and reopen Goggles.')
    if 'no screen capture' in text or 'video capture ended' in text or 'video capture stalled' in text:
        return ('Could not capture video',
                'Try the test pattern or pick another screen or window. If the test pattern works, '
                'check Screen Recording permission for Goggles in System Settings.')
    if 'several goggles' in text or 'several dji devices' in text:
        return ('Choose one pair of goggles',
                'Disconnect the other DJI devices, then press Start again.')
    if 'not supported' in text or 'unknown dji model' in text:
        return ('Goggles not supported',
                'This connection supports Goggles 3, Goggles 2 and Integra. '
                'The connected device could not be matched to a supported model.')
    if any(s in text for s in ('goggles not found', 'never answered', 'usbgone', 'no device', 'usb access')):
        return ('Check the goggles connection',
                'Reconnect a data cable and switch the goggles on. For Goggles 2 / Integra on Mac, '
                'use USB-A to USB-C, with an adapter if needed, and open More > DJI Virtual Flight.')
    if code == 0:
        return 'Stream finished', 'Press Start when you want to send video again.'
    return ('Streaming stopped',
            'The video could not continue. Try again, or choose the test pattern to check the connection. '
            'Use Open log if you need diagnostic details.')


def stream_status(lines):
    """One line for the window from what the streamer has printed so far."""
    step = ''
    for ln in lines:
        t = ln.strip()
        if t.startswith('PICTURE IN GOGGLES') or t.startswith('send '):
            step = 'The picture is in the goggles.'
        elif t.startswith(('VIDEO SENT:', 'BRIDGE STATS:')):
            step = 'Video is being sent. Check the picture in the goggles.'
        elif t.startswith('MODEL:'):
            model = t.split('|')[0].removeprefix('MODEL:').strip()
            step = model + (' connected. Open More > DJI Virtual Flight.' if 'path=bridge' in t else ' connected. Setting up…')
        elif t.startswith('ACTION:'):
            step = t.removeprefix('ACTION:').strip()
        elif t.startswith('ADAPTING:'):
            step = 'Adjusting the video to fit these goggles. Please wait…'
        elif t.startswith('RECOVERING:'):
            step = 'Reconnecting to the selected window. Please wait…'
        elif t.startswith('Virtual Flight connected:'):
            step = 'Virtual Flight connected. Starting the video…'
        elif t.startswith('Starting stock video:'):
            step = 'Open More > DJI Virtual Flight. Waiting for the goggles…'
        elif t.startswith('The goggles disconnected'):
            step = 'Reconnect the goggles, then reopen More > DJI Virtual Flight.'
        elif t.startswith('Waiting for the goggles on USB'):
            step = 'Connect a data cable, then switch the goggles on. For Goggles 2 / Integra, use USB-A to USB-C.'
        elif t.startswith('The goggles are connected but not answering') or t.startswith('The goggles are on USB but'):
            step = 'Waiting for the goggles to answer. Are they switched on?'
        elif t.startswith('Enabling temporary service mode') or t.startswith('Waiting for adb'):
            step = 'Turning on service mode…'
        elif t[:1] == '[' and t[2:5] == '/6]':
            step = 'Setting up the goggles, step %s of 6. This can take a minute.' % t[1]
        elif t.startswith('Already in service mode') or t.startswith('Goggles already set up'):
            step = 'Goggles already set up…'
        elif t.startswith('Choosing how to grab') or t.startswith('Streaming with') or t.startswith('try '):
            step = 'Starting the video…'
    return step or 'Looking for the goggles…'
