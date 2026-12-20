import re

with open("jwt_private.pem") as f:
    priv = f.read().strip()
with open("jwt_public.pem") as f:
    pub = f.read().strip()
with open(".env") as f:
    env = f.read()

env = re.sub(
    r"JWT_PRIVATE_KEY=.*?(?=\nJWT_PUBLIC_KEY)",
    'JWT_PRIVATE_KEY="' + priv + '"',
    env,
    flags=re.DOTALL,
)
env = re.sub(
    r"JWT_PUBLIC_KEY=.*?(?=\n)",
    'JWT_PUBLIC_KEY="' + pub + '"',
    env,
    flags=re.DOTALL,
)

with open(".env", "w") as f:
    f.write(env)
print(".env updated")
