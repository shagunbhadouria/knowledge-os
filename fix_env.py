import re

priv = open('jwt_private.pem').read().strip()
pub = open('jwt_public.pem').read().strip()
env = open('.env').read()

env = re.sub(r'JWT_PRIVATE_KEY=.*?(?=\nJWT_PUBLIC_KEY)', 'JWT_PRIVATE_KEY="' + priv + '"', env, flags=re.DOTALL)
env = re.sub(r'JWT_PUBLIC_KEY=.*?(?=\n)', 'JWT_PUBLIC_KEY="' + pub + '"', env, flags=re.DOTALL)

open('.env', 'w').write(env)
print('.env updated')