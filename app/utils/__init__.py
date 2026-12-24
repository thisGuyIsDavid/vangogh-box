import platform

def is_running_on_rpi():
    os_name = platform.system()
    return os_name == 'Linux'