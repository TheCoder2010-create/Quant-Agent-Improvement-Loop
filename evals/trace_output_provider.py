import json

def call_api(prompt, options, context):
    return {'output': (context.get('vars') or {}).get('answer', '')}
