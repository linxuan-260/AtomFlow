"""Historical script contracts. Unknown packages require the custom task wizard."""
_CPU = {'VASP20': 'check92', 'pressure92': 'scan', 'RAnew': 'RAnew',
        'conv92': 'full', 'cut92': 'full'}
_GPU = {'RA873', 'RA1500', 'pair300', 'SAnew', 'Hf_check'} | {
    f'{kind}zero{i}' for kind in ('RA', 'SA') for i in range(1, 4)
}


def plan(name):
    if name in _CPU:
        return {'cpu': 20, 'gpu': 0, 'script': 'start.sh', 'arg': _CPU[name]}
    if name in _GPU:
        script, arg = ('run.sh', 'quick') if name == 'Hf_check' else ('start.sh', 'full')
        return {'cpu': 1, 'gpu': 1, 'script': script, 'arg': arg}
    return None
