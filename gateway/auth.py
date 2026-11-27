"""
Autenticacao por JWT (TAREFA 1).

Os usuarios vem da variavel USUARIOS no formato nome:senha:papel separado por
virgula. Nao e um cadastro de verdade, mas da pra trocar tudo sem mexer no codigo.
"""
import hmac
import os
import time
import uuid

import jwt
from fastapi import Depends, HTTPException
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer

SEGREDO = os.getenv("JWT_SEGREDO", "troque-este-segredo")
ALGORITMO = "HS256"
EXPIRA_MIN = int(os.getenv("JWT_EXPIRA_MIN", "60"))

_bearer = HTTPBearer(auto_error=False)


def carregar_usuarios(texto):
    usuarios = {}
    for item in texto.split(","):
        partes = item.strip().split(":")
        if len(partes) < 2 or not partes[0]:
            continue
        papel = partes[2] if len(partes) > 2 else "usuario"
        usuarios[partes[0]] = (partes[1], papel)
    return usuarios


USUARIOS = carregar_usuarios(os.getenv("USUARIOS", "demo:demo123:usuario,admin:admin123:admin"))


def autenticar(nome, senha):
    """Devolve o papel do usuario, ou None se nome/senha estiverem errados."""
    registro = USUARIOS.get(nome)
    if registro is None:
        hmac.compare_digest(senha.encode(), b"x" * 8)  # gasta o mesmo tempo pra nao entregar quem existe
        return None
    if not hmac.compare_digest(senha.encode(), registro[0].encode()):
        return None
    return registro[1]


def emitir_token(nome, papel):
    agora = int(time.time())
    claims = {"sub": nome, "papel": papel, "iat": agora,
              "exp": agora + EXPIRA_MIN * 60, "jti": str(uuid.uuid4())}
    return jwt.encode(claims, SEGREDO, algorithm=ALGORITMO)


def validar_token(token):
    return jwt.decode(token, SEGREDO, algorithms=[ALGORITMO], options={"require": ["exp", "sub"]})


def _nao_autorizado(motivo):
    return HTTPException(401, motivo, headers={"WWW-Authenticate": "Bearer"})


def usuario_atual(cred: HTTPAuthorizationCredentials = Depends(_bearer)):
    if cred is None:
        raise _nao_autorizado("token ausente, faca login em /login")
    try:
        return validar_token(cred.credentials)
    except jwt.ExpiredSignatureError:
        raise _nao_autorizado("token expirado")
    except jwt.InvalidTokenError:
        raise _nao_autorizado("token invalido")


def somente_admin(usuario=Depends(usuario_atual)):
    if usuario.get("papel") != "admin":
        raise HTTPException(403, "so admin pode usar essa rota")
    return usuario
