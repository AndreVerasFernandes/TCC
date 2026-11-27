"""
Raspberry Pi (na cozinha) — botão → peso + foto → QR code da bandeja → envio para a API.

As duas fotos de cada prato são tiradas aqui, em momentos diferentes:
  • Botão SAÍDA   (GPIO17, pino 11) → prato pronto, antes de ir para o paciente.
  • Botão RETORNO (GPIO27, pino 13) → o mesmo prato quando volta com as sobras.
Com dois botões, o paciente pode ter mais de uma bandeja fora (ex.: café ainda não
voltou e o lanche já saiu). Para usar um botão só, defina PINO_BOTAO_RETORNO="" e a
API deduz: se há bandeja fora, é retorno; senão, saída.

Baseado no fluxoSemEnvioPI.py (leitura do HX711 e captura com fswebcam mantidas).
Novidades:
  • Tara fixa do prato descontada do peso (TARA_PRATO_G).
  • QR code da bandeja lido na própria foto (OpenCV) → código do paciente.
  • Envio para POST /capturas/ informando se é SAÍDA ('pre') ou RETORNO ('pos').
  • Sem internet: a captura fica numa fila local e é reenviada depois,
    com o horário original da captura.

Dependências no Raspberry:
    sudo apt install fswebcam python3-opencv python3-requests python3-lgpio python3-gpiozero

Configuração por variáveis de ambiente (ou edite os valores padrão abaixo):
    API_URL=https://sua-api.exemplo.com
    CODIGO_DISPOSITIVO=PI-01             (cadastrado em /dispositivos)
    DISPOSITIVO_API_KEY=...              (igual ao do .env da API; vazio se não usar)
    TARA_PRATO_G=350                     (peso do prato vazio, em gramas)
    PINO_BOTAO_SAIDA=17  PINO_BOTAO_RETORNO=27

Guardanapos, copos e talheres descartáveis podem ficar no prato: a IA conta esses
objetos na foto e a API desconta o peso deles (tabela PESOS_NAO_ALIMENTARES_G da API).
Mantenha só o prato e o que estiver sobre ele na balança (sem a bandeja).
"""

import json
import os
import shutil
import subprocess
import threading
import time
from datetime import datetime
from signal import pause

import cv2
import lgpio
import requests
from gpiozero import Button

# ==========================================
# CONFIGURAÇÕES
# ==========================================
DT = 5
SCK = 6
PINO_BOTAO_SAIDA = int(os.getenv("PINO_BOTAO_SAIDA", "17"))      # GPIO17 (pino físico 11)
_pino_retorno = os.getenv("PINO_BOTAO_RETORNO", "27")            # GPIO27 (pino físico 13)
PINO_BOTAO_RETORNO = int(_pino_retorno) if _pino_retorno.strip() else None
ARQUIVO_CALIBRACAO = "calibracao_hx711.json"
PASTA_FOTOS = "/home/tcc/fotos"
PASTA_PENDENTES = "/home/tcc/pendentes"   # capturas aguardando envio

API_URL = os.getenv("API_URL", "http://192.168.0.10:8000").rstrip("/")
CODIGO_DISPOSITIVO = os.getenv("CODIGO_DISPOSITIVO", "PI-01")
API_KEY = os.getenv("DISPOSITIVO_API_KEY", "")
TARA_PRATO_G = float(os.getenv("TARA_PRATO_G", "350"))   # peso do prato vazio (g)
INTERVALO_REENVIO_S = 60
TIMEOUT_ENVIO_S = 30

os.makedirs(PASTA_FOTOS, exist_ok=True)
os.makedirs(PASTA_PENDENTES, exist_ok=True)

# ==========================================
# 1. CARREGAR CALIBRAÇÃO DO JSON
# ==========================================
try:
    with open(ARQUIVO_CALIBRACAO, "r", encoding="utf-8") as f:
        calibracao = json.load(f)
    OFFSET = calibracao["offset"]
    FATOR_ESCALA = calibracao["fator_escala"]
    # A tara também pode ficar no JSON de calibração: {"tara_prato_g": 350}
    TARA_PRATO_G = float(calibracao.get("tara_prato_g", TARA_PRATO_G))
    print(f"Calibração carregada! (Offset: {OFFSET:.2f} | Escala: {FATOR_ESCALA:.4f} | Tara: {TARA_PRATO_G:.0f} g)")
except FileNotFoundError:
    print(f"ERRO CRÍTICO: Arquivo '{ARQUIVO_CALIBRACAO}' não encontrado.")
    print("Rode o script de calibração primeiro antes de iniciar este programa.")
    exit(1)

# ==========================================
# 2. INICIALIZAÇÃO DO HX711 (LGPIO) — igual ao original
# ==========================================
chip = lgpio.gpiochip_open(0)
lgpio.gpio_claim_input(chip, DT)
lgpio.gpio_claim_output(chip, SCK, 0)


def ler_hx711():
    while lgpio.gpio_read(chip, DT) == 1:
        time.sleep(0.001)

    valor = 0
    for _ in range(24):
        lgpio.gpio_write(chip, SCK, 1)
        valor = (valor << 1) | lgpio.gpio_read(chip, DT)
        lgpio.gpio_write(chip, SCK, 0)

    # Pulso extra: ganho 128 para o canal A
    lgpio.gpio_write(chip, SCK, 1)
    lgpio.gpio_write(chip, SCK, 0)

    # Converter complemento de dois (24 bits)
    if valor & 0x800000:
        valor -= 0x1000000

    return valor


def obter_peso(amostras=10):
    # Descarta as 2 primeiras leituras para evitar ruído
    for _ in range(2):
        ler_hx711()

    leituras = []
    for _ in range(amostras):
        leituras.append(ler_hx711())
        time.sleep(0.02)

    media_bruta = sum(leituras) / len(leituras)
    peso = (media_bruta - OFFSET) / FATOR_ESCALA
    return round(peso, 2)


# ==========================================
# 3. QR CODE DA BANDEJA
# ==========================================
_detector_qr = cv2.QRCodeDetector()


def ler_qrcode(caminho_foto: str) -> str | None:
    """Procura o QR code na foto. Tenta a imagem original, em tons de cinza e ampliada."""
    imagem = cv2.imread(caminho_foto)
    if imagem is None:
        return None
    cinza = cv2.cvtColor(imagem, cv2.COLOR_BGR2GRAY)
    tentativas = [imagem, cinza, cv2.resize(cinza, None, fx=1.5, fy=1.5, interpolation=cv2.INTER_CUBIC)]
    for img in tentativas:
        texto, _, _ = _detector_qr.detectAndDecode(img)
        if texto:
            return texto.strip()
    return None


# ==========================================
# 4. ENVIO PARA A API (com fila offline)
# ==========================================
_lock_envio = threading.Lock()


def enviar(caminho_foto: str, peso_g: float, codigo_paciente: str, capturada_em: str,
           momento: str | None = None) -> dict:
    """Envia uma captura para POST /capturas/. Lança exceção se não conseguir."""
    dados = {
        "peso_g": f"{peso_g:.1f}",
        "codigo_paciente": codigo_paciente,
        "codigo_dispositivo": CODIGO_DISPOSITIVO,
        "capturada_em": capturada_em,
    }
    if momento:
        dados["momento"] = momento
    with open(caminho_foto, "rb") as foto:
        resposta = requests.post(
            f"{API_URL}/capturas/",
            files={"imagem": (os.path.basename(caminho_foto), foto, "image/jpeg")},
            data=dados,
            headers={"X-API-Key": API_KEY} if API_KEY else {},
            timeout=TIMEOUT_ENVIO_S,
        )
    if resposta.status_code >= 500:
        raise ConnectionError(f"Servidor indisponível ({resposta.status_code})")
    corpo = resposta.json()
    if resposta.status_code >= 400:
        # Erro de regra (ex.: QR desconhecido, refeição já registrada): não adianta reenviar
        raise ValueError(corpo.get("detail", corpo))
    return corpo


def guardar_pendente(caminho_foto: str, peso_g: float, codigo_paciente: str, capturada_em: str,
                     momento: str | None) -> None:
    nome = os.path.splitext(os.path.basename(caminho_foto))[0]
    destino_foto = os.path.join(PASTA_PENDENTES, os.path.basename(caminho_foto))
    shutil.copy2(caminho_foto, destino_foto)
    with open(os.path.join(PASTA_PENDENTES, f"{nome}.json"), "w", encoding="utf-8") as f:
        json.dump({"foto": destino_foto, "peso_g": peso_g, "codigo_paciente": codigo_paciente,
                   "capturada_em": capturada_em, "momento": momento}, f)
    print("Sem conexão com a API: captura guardada para reenvio automático.")


def mostrar_resposta(r: dict) -> None:
    acao = "SAÍDA" if r["momento"] == "pre" else "RETORNO"
    print(f"✔ {acao} — {r['paciente']} (leito {r.get('leito') or '-'}) — {r['tipo_refeicao']} — {r['peso_g']} g")
    print(f"  {r['mensagem']}")
    for aviso in r.get("avisos", []):
        print(f"  ⚠ {aviso}")


def reenviar_pendentes() -> None:
    """Reenvia as capturas guardadas, da mais antiga para a mais nova."""
    with _lock_envio:
        pendentes = []
        for arquivo in os.listdir(PASTA_PENDENTES):
            if arquivo.endswith(".json"):
                caminho_json = os.path.join(PASTA_PENDENTES, arquivo)
                with open(caminho_json, encoding="utf-8") as f:
                    pendentes.append((caminho_json, json.load(f)))
        # ordem real das capturas (a saída precisa chegar antes do retorno)
        pendentes.sort(key=lambda item: item[1]["capturada_em"])
        for caminho_json, p in pendentes:
            try:
                mostrar_resposta(enviar(p["foto"], p["peso_g"], p["codigo_paciente"], p["capturada_em"],
                                        p.get("momento")))
            except (requests.RequestException, ConnectionError):
                return  # ainda sem conexão; tenta no próximo ciclo
            except ValueError as e:
                print(f"Captura pendente recusada pela API ({e}); descartada.")
            os.remove(caminho_json)
            if os.path.exists(p["foto"]):
                os.remove(p["foto"])


def ciclo_reenvio() -> None:
    while True:
        time.sleep(INTERVALO_REENVIO_S)
        try:
            reenviar_pendentes()
        except Exception as e:
            print(f"Erro no reenvio: {e}")


# ==========================================
# 5. BOTÃO: PESO + FOTO + QR + ENVIO
# ==========================================
_ocupado = threading.Lock()


def capturar_dados(momento: str | None = None):
    if not _ocupado.acquire(blocking=False):
        print("Aguarde: a captura anterior ainda está sendo processada.")
        return
    try:
        agora = datetime.now().astimezone()
        timestamp = agora.strftime("%Y%m%d_%H%M%S_%f")   # microssegundos: nomes nunca se repetem
        caminho_foto = os.path.join(PASTA_FOTOS, f"foto_{timestamp}_{momento or 'auto'}.jpg")

        nome_botao = {"pre": "SAÍDA", "pos": "RETORNO"}.get(momento, "CAPTURA")
        print(f"\n--- Botão {nome_botao} pressionado! ---")

        # 1. Peso (descontando a tara do prato)
        print("Lendo peso da balança...")
        peso_bruto = obter_peso(amostras=10)
        peso_comida = round(peso_bruto - TARA_PRATO_G, 1)
        print(f"Peso bruto: {peso_bruto:.1f} g | Tara: {TARA_PRATO_G:.0f} g | Comida: {peso_comida:.1f} g")
        if peso_comida < -20:
            print("⚠ Peso abaixo da tara: confira se o prato está na balança e se a tara está correta.")
        peso_comida = max(0.0, peso_comida)

        # 2. Foto
        print("Capturando foto...")
        resultado = subprocess.run(["fswebcam", "-r", "1280x720", "--no-banner", caminho_foto])
        if resultado.returncode != 0 or not os.path.exists(caminho_foto):
            print("Erro ao capturar imagem!")
            return
        print(f"Foto salva: {caminho_foto}")

        # 3. QR code da bandeja
        codigo = ler_qrcode(caminho_foto)
        if not codigo:
            print("✖ QR code da bandeja não encontrado na foto. Reposicione a bandeja e aperte o botão de novo.")
            return
        print(f"Paciente (QR): {codigo}")

        # 4. Envio
        capturada_em = agora.isoformat(timespec="milliseconds")
        reenviar_pendentes()  # mantém a ordem: pendentes antigos primeiro
        with _lock_envio:
            try:
                mostrar_resposta(enviar(caminho_foto, peso_comida, codigo, capturada_em, momento))
            except (requests.RequestException, ConnectionError) as e:
                print(f"Falha de comunicação: {e}")
                guardar_pendente(caminho_foto, peso_comida, codigo, capturada_em, momento)
            except ValueError as e:
                print(f"✖ A API recusou a captura: {e}")
    finally:
        _ocupado.release()


if PINO_BOTAO_RETORNO is None:
    # Um botão só: a API deduz se é saída ou retorno
    botao_saida = Button(PINO_BOTAO_SAIDA, pull_up=True, bounce_time=0.3)
    botao_saida.when_pressed = lambda: capturar_dados(None)
else:
    botao_saida = Button(PINO_BOTAO_SAIDA, pull_up=True, bounce_time=0.3)
    botao_retorno = Button(PINO_BOTAO_RETORNO, pull_up=True, bounce_time=0.3)
    botao_saida.when_pressed = lambda: capturar_dados("pre")
    botao_retorno.when_pressed = lambda: capturar_dados("pos")

# ==========================================
# 6. EXECUÇÃO PRINCIPAL
# ==========================================
try:
    print(f"\nSistema iniciado! API: {API_URL} | Dispositivo: {CODIGO_DISPOSITIVO}")
    if PINO_BOTAO_RETORNO is None:
        print("Modo um botão: coloque o prato (QR code visível) e aperte o botão. Ctrl+C para sair.")
    else:
        print("Prato saindo da cozinha → botão SAÍDA. Prato voltando com sobras → botão RETORNO.")
        print("Descartáveis podem ficar no prato (o sistema desconta). Ctrl+C para sair.")
    threading.Thread(target=ciclo_reenvio, daemon=True).start()
    reenviar_pendentes()
    pause()

except KeyboardInterrupt:
    print("\nEncerrando sistema...")

finally:
    lgpio.gpio_write(chip, SCK, 0)
    lgpio.gpiochip_close(chip)
    print("Pinos GPIO liberados com segurança.")
