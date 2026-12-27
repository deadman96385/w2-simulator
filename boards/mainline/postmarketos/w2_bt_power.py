"""BlueZ can report Powered=yes after a radio transition failed."""
def ready(properties):
    power = properties.get('Powered')
    state = properties.get('PowerState')
    return bool(power and power.value and (state is None or state.value == 'on'))


def status(output):
    fields = {}
    for line in output.splitlines():
        key, _, value = line.strip().partition(':')
        if key in ('Powered', 'PowerState'):
            fields[key] = value.strip()
    if 'Powered' not in fields:
        return 'No controller'
    on = fields['Powered'] == 'yes'
    if fields.get('PowerState', 'on' if on else 'off') != ('on' if on else 'off'):
        return 'Check radio'
    return 'Powered' if on else 'Off'
