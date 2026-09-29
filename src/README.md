# Mask R-CNN para alimentos brasileiros

Projeto simples de TCC para reconhecimento e segmentação de 20 classes de alimentos usando Mask R-CNN ResNet-50 FPN no PyTorch/TorchVision.

## Estrutura do dataset

O padrão esperado é `classe/alimento0000.jpg` e `classe/alimento0000_.jpg`. O nome da pasta define a classe. A máscara JPEG é binarizada com `mask > 127`; cada componente conectado vira uma instância, com bounding box calculada automaticamente.

## Instalação no GitHub Codespaces

```bash
pip install -r requirements.txt
```

## Sanity check

Antes do treinamento, valide todos os pares, dimensões, targets, DataLoader e o modelo:

```bash
python sanity_check.py --data-root "Brazilian food images/training_set"
```

O comando também salva `outputs/sanity_check.png` com imagem, máscara, máscara binária, bounding boxes e classe.

## Treinamento

```bash
python train.py --data-root "Brazilian food images/training_set" --epochs 20
```

O programa detecta CUDA automaticamente, divide os 915 pares em 80% treino e 20% validação, usa DataLoader com `batch_size=2`, flip horizontal no treino, SGD e `StepLR`. Os checkpoints ficam em `checkpoints/best.pth` e `checkpoints/last.pth`.

Para continuar um treinamento:

```bash
python train.py --resume checkpoints/last.pth --epochs 40
```

## Avaliação e gráficos

Depois de existir `checkpoints/best.pth`, execute:

```bash
python evaluate.py --checkpoint checkpoints/best.pth
```

O comando avalia exatamente o split de validação 80/20 e salva em `outputs/evaluation/`:

- `confusion_matrix.png`: matriz real versus predito, com background;
- `box_metrics_curves.png`: precision, recall e F1 de bounding boxes por limiar de confiança;
- `precision_recall_curve.png`: curva Precision-Recall;
- `predictions.csv`: labels reais, labels preditos, confiança e IoU;
- `metrics.json`: resumo numérico;
- `example_*.png`: comparação visual entre ground truth e predições.

O matching considera uma predição correta quando o IoU da bounding box é pelo menos `0.5`. Os limiares podem ser alterados com `--score-threshold` e `--iou-threshold`.

## Testes

```bash
pytest -q
```

Os testes usam imagens sintéticas e não exigem download dos pesos COCO. O treino real usa os pesos pré-treinados do COCO na primeira execução.