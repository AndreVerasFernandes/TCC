from gpiozero import Button
from signal import pause
from datetime import datetime
import subprocess
import os
import time
import json
import lgpio

# ==========================================
# CONFIGURAÇÕES DE HARDWARE E ARQUIVOS
# ==========================================
DT = 5
SCK = 6
ARQUIVO_CALIBRACAO = "calibracao_hx711.json"
PASTA_FOTOS = "/home/tcc/fotos"

os.makedirs(PASTA_FOTOS, exist_ok=True)

# ==========================================
# 1. CARREGAR CALIBRAÇÃO DO JSON
# ==========================================
try:
    with open(ARQUIVO_CALIBRACAO, "r", encoding="utf-8") as f:
        calibracao = json.load(f)
    OFFSET = calibracao["offset"]
    FATOR_ESCALA = calibracao["fator_escala"]
    print(f"Calibração carregada! (Offset: {OFFSET:.2f} | Escala: {FATOR_ESCALA:.4f})")
except FileNotFoundError:
    print(f"ERRO CRÍTICO: Arquivo '{ARQUIVO_CALIBRACAO}' não encontrado.")
    print("Rode o script de calibração primeiro antes de iniciar este programa.")
    exit(1)

# ==========================================
# 2. INICIALIZAÇÃO DO HX711 (LGPIO)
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
# 3. BOTÃO E CAPTURA (FOTO + PESO)
# ==========================================
# Botão no GPIO17 (pino físico 11)
botao = Button(17, pull_up=True, bounce_time=0.3)

def capturar_dados():
    timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    nome_foto = f"foto_{timestamp}.jpg"
    caminho_foto = os.path.join(PASTA_FOTOS, nome_foto)

    print("\n--- Botão pressionado! ---")
    
    # 1. Lê o peso da balança e salva na variável
    print("Lendo peso da balança...")
    peso_atual = obter_peso(amostras=10)
    print(f"Peso registrado: {peso_atual} (salvo na variável 'peso_atual')")

    # 2. Captura a foto com fswebcam
    print("Capturando foto...")
    resultado = subprocess.run([
        "fswebcam",
        "-r", "1280x720",
        "--no-banner",
        caminho_foto
    ])

    if resultado.returncode == 0:
        print(f"Foto salva: {caminho_foto}")
        print(f"Resumo do registro -> Arquivo: {nome_foto} | Peso: {peso_atual}")
    else:
        print("Erro ao capturar imagem!")

# Associa a função ao pressionamento do botão
botao.when_pressed = capturar_dados

# ==========================================
# 4. EXECUÇÃO PRINCIPAL
# ==========================================
try:
    print("\nSistema iniciado e pronto!")
    print("Pressione o botão para registrar o peso e tirar a foto (Ctrl+C para sair).")
    pause()

except KeyboardInterrupt:
    print("\nEncerrando sistema...")

finally:
    lgpio.gpio_write(chip, SCK, 0)
    lgpio.gpiochip_close(chip)
    print("Pinos GPIO liberados com segurança.")