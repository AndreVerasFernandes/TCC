# requirements.txt
# torch>=2.0.0
# torchvision>=0.15.0
# opencv-python>=4.8.0
# numpy>=1.24.0
# Pillow>=10.0.0
# albumentations>=1.3.0
# scikit-learn>=1.3.0
# pandas>=2.0.0
# matplotlib>=3.7.0
# tqdm>=4.65.0

import os
import cv2
import numpy as np
import pandas as pd
from pathlib import Path
from typing import Tuple, List, Dict, Optional
from dataclasses import dataclass
import json

import torch
import torch.nn as nn
import torch.nn.functional as F
from torch.utils.data import Dataset, DataLoader
from torchvision import transforms
import albumentations as A
from albumentations.pytorch import ToTensorV2
from sklearn.model_selection import train_test_split
from tqdm import tqdm
import matplotlib.pyplot as plt


# =============================================================================
# CONFIGURAÇÕES E CONSTANTES
# =============================================================================

@dataclass
class Config:
    # Dataset
    data_root: str = "./brazilian_food_dataset"
    image_size: int = 256
    num_classes: int = 20  # 20 classes de alimentos brasileiros
    
    # Treinamento
    batch_size: int = 16
    epochs: int = 100
    learning_rate: float = 1e-4
    device: str = "cuda" if torch.cuda.is_available() else "cpu"
    
    # Modelo
    encoder_name: str = "resnet34"  # ou "efficientnet-b0"
    
    # Conversão pixel → gramas (calibração necessária)
    # Estes valores devem ser calibrados com dados reais do hospital
    pixel_to_gram_factor: Dict[str, float] = None
    
    def __post_init__(self):
        # Fatores de conversão estimados (g/cm²) - CALIBRAR COM DADOS REAIS
        self.pixel_to_gram_factor = {
            "arroz": 0.8,      # densidade média
            "feijao": 0.9,
            "carne": 1.1,
            "frango": 1.0,
            "salada": 0.3,
            "legumes": 0.5,
            "massa": 0.7,
            "batata": 0.9,
            "default": 0.6
        }

config = Config()


# =============================================================================
# DATASET E AUGMENTATION
# =============================================================================

class BrazilianFoodDataset(Dataset):
    """
    Dataset para imagens de comida brasileira com máscaras de segmentação.
    
    Estrutura esperada:
    data_root/
        training_set/
            food0000/          # imagem da refeição
            food0000_/         # máscara de segmentação
            food0001/
            food0001_/
            ...
    """
    
    CLASSES = [
        "arroz", "feijao", "carne", "frango", "peixe",
        "salada", "legumes", "massa", "batata", "mandioca",
        "farofa", "vinagrete", "ovo", "queijo", "pao",
        "sopa", "frutas", "doce", "suco", "outros"
    ]
    
    def __init__(
        self, 
        root_dir: str, 
        transform: Optional[A.Compose] = None,
        mode: str = "train"
    ):
        self.root_dir = Path(root_dir)
        self.transform = transform
        self.mode = mode
        
        # Encontrar pares imagem-máscara
        self.samples = self._load_samples()
        
    def _load_samples(self) -> List[Dict]:
        samples = []
        training_set = self.root_dir / "training_set"
        
        if not training_set.exists():
            raise FileNotFoundError(f"Diretório não encontrado: {training_set}")
        
        # Procurar por pares imagem/máscara
        for item in sorted(training_set.iterdir()):
            if item.is_dir() and not item.name.endswith("_"):
                mask_dir = item.parent / f"{item.name}_"
                if mask_dir.exists():
                    # Encontrar arquivos de imagem
                    img_files = list(item.glob("*.jpg")) + list(item.glob("*.png"))
                    mask_files = list(mask_dir.glob("*.jpg")) + list(mask_dir.glob("*.png"))
                    
                    if img_files and mask_files:
                        samples.append({
                            "image_path": img_files[0],
                            "mask_path": mask_files[0],
                            "food_id": item.name,
                            "class_name": self._infer_class(item.name)
                        })
        
        return samples
    
    def _infer_class(self, food_id: str) -> str:
        """Infere a classe do alimento baseado no ID ou estrutura de pastas"""
        # Em um cenário real, você teria um mapeamento explícito
        # Por ora, retornamos uma classe padrão
        return "outros"
    
    def __len__(self) -> int:
        return len(self.samples)
    
    def __getitem__(self, idx: int) -> Dict:
        sample = self.samples[idx]
        
        # Carregar imagem e máscara
        image = cv2.imread(str(sample["image_path"]))
        image = cv2.cvtColor(image, cv2.COLOR_BGR2RGB)
        
        mask = cv2.imread(str(sample["mask_path"]), cv2.IMREAD_GRAYSCALE)
        
        # Binarizar máscara (0 ou 1)
        mask = (mask > 127).astype(np.float32)
        
        # Aplicar augmentations
        if self.transform:
            transformed = self.transform(image=image, mask=mask)
            image = transformed["image"]
            mask = transformed["mask"]
        
        return {
            "image": image,
            "mask": mask.unsqueeze(0) if isinstance(mask, torch.Tensor) else mask,
            "food_id": sample["food_id"],
            "class_name": sample["class_name"]
        }


def get_transforms(mode: str = "train") -> A.Compose:
    """Retorna transforms para treino ou validação"""
    
    if mode == "train":
        return A.Compose([
            A.Resize(config.image_size, config.image_size),
            A.HorizontalFlip(p=0.5),
            A.VerticalFlip(p=0.2),
            A.RandomRotate90(p=0.3),
            A.RandomBrightnessContrast(
                brightness_limit=0.2, 
                contrast_limit=0.2, 
                p=0.5
            ),
            A.HueSaturationValue(
                hue_shift_limit=10,
                sat_shift_limit=20,
                val_shift_limit=10,
                p=0.3
            ),
            A.GaussNoise(var_limit=(10, 50), p=0.2),
            A.Normalize(
                mean=[0.485, 0.456, 0.406],
                std=[0.229, 0.224, 0.225]
            ),
            ToTensorV2()
        ])
    else:
        return A.Compose([
            A.Resize(config.image_size, config.image_size),
            A.Normalize(
                mean=[0.485, 0.456, 0.406],
                std=[0.229, 0.224, 0.225]
            ),
            ToTensorV2()
        ])


# =============================================================================
# MODELO: U-NET PARA SEGMENTAÇÃO
# =============================================================================

class DoubleConv(nn.Module):
    """Bloco de dupla convolução do U-Net"""
    
    def __init__(self, in_channels: int, out_channels: int):
        super().__init__()
        self.conv = nn.Sequential(
            nn.Conv2d(in_channels, out_channels, 3, padding=1),
            nn.BatchNorm2d(out_channels),
            nn.ReLU(inplace=True),
            nn.Conv2d(out_channels, out_channels, 3, padding=1),
            nn.BatchNorm2d(out_channels),
            nn.ReLU(inplace=True)
        )
    
    def forward(self, x):
        return self.conv(x)


class UNet(nn.Module):
    """
    U-Net para segmentação semântica de alimentos.
    Arquitetura clássica, eficiente para datasets médios.
    """
    
    def __init__(self, in_channels: int = 3, out_channels: int = 1):
        super().__init__()
        
        # Encoder
        self.enc1 = DoubleConv(in_channels, 64)
        self.enc2 = DoubleConv(64, 128)
        self.enc3 = DoubleConv(128, 256)
        self.enc4 = DoubleConv(256, 512)
        
        # Bottleneck
        self.bottleneck = DoubleConv(512, 1024)
        
        # Decoder
        self.upconv4 = nn.ConvTranspose2d(1024, 512, 2, stride=2)
        self.dec4 = DoubleConv(1024, 512)
        
        self.upconv3 = nn.ConvTranspose2d(512, 256, 2, stride=2)
        self.dec3 = DoubleConv(512, 256)
        
        self.upconv2 = nn.ConvTranspose2d(256, 128, 2, stride=2)
        self.dec2 = DoubleConv(256, 128)
        
        self.upconv1 = nn.ConvTranspose2d(128, 64, 2, stride=2)
        self.dec1 = DoubleConv(128, 64)
        
        # Saída
        self.final = nn.Conv2d(64, out_channels, 1)
        
        self.pool = nn.MaxPool2d(2)
        self.dropout = nn.Dropout2d(0.3)
        
    def forward(self, x):
        # Encoder
        e1 = self.enc1(x)
        e2 = self.enc2(self.pool(e1))
        e3 = self.enc3(self.pool(e2))
        e4 = self.enc4(self.pool(e3))
        
        # Bottleneck
        b = self.bottleneck(self.pool(e4))
        b = self.dropout(b)
        
        # Decoder com skip connections
        d4 = self.upconv4(b)
        d4 = torch.cat([d4, e4], dim=1)
        d4 = self.dec4(d4)
        
        d3 = self.upconv3(d4)
        d3 = torch.cat([d3, e3], dim=1)
        d3 = self.dec3(d3)
        
        d2 = self.upconv2(d3)
        d2 = torch.cat([d2, e2], dim=1)
        d2 = self.dec2(d2)
        
        d1 = self.upconv1(d2)
        d1 = torch.cat([d1, e1], dim=1)
        d1 = self.dec1(d1)
        
        return torch.sigmoid(self.final(d1))


# =============================================================================
# MÉTRICAS E LOSS
# =============================================================================

class DiceLoss(nn.Module):
    """Dice Loss para segmentação - robusta a desbalanceamento de classes"""
    
    def __init__(self, smooth: float = 1e-6):
        super().__init__()
        self.smooth = smooth
    
    def forward(self, pred: torch.Tensor, target: torch.Tensor) -> torch.Tensor:
        pred = pred.contiguous().view(-1)
        target = target.contiguous().view(-1)
        
        intersection = (pred * target).sum()
        dice = (2. * intersection + self.smooth) / (
            pred.sum() + target.sum() + self.smooth
        )
        
        return 1 - dice


class CombinedLoss(nn.Module):
    """Combina BCE + Dice Loss"""
    
    def __init__(self, bce_weight: float = 0.5):
        super().__init__()
        self.bce = nn.BCELoss()
        self.dice = DiceLoss()
        self.bce_weight = bce_weight
    
    def forward(self, pred: torch.Tensor, target: torch.Tensor) -> torch.Tensor:
        return self.bce_weight * self.bce(pred, target) + \
               (1 - self.bce_weight) * self.dice(pred, target)


def iou_score(pred: torch.Tensor, target: torch.Tensor, threshold: float = 0.5) -> float:
    """Calcula Intersection over Union"""
    pred = (pred > threshold).float()
    target = target.float()
    
    intersection = (pred * target).sum()
    union = pred.sum() + target.sum() - intersection
    
    if union == 0:
        return 1.0
    
    return (intersection / union).item()


# =============================================================================
# TREINAMENTO
# =============================================================================

class Trainer:
    def __init__(self, model: nn.Module, device: str):
        self.model = model.to(device)
        self.device = device
        self.criterion = CombinedLoss()
        self.optimizer = torch.optim.AdamW(
            model.parameters(), 
            lr=config.learning_rate,
            weight_decay=1e-5
        )
        self.scheduler = torch.optim.lr_scheduler.ReduceLROnPlateau(
            self.optimizer, mode='min', patience=5, factor=0.5
        )
        
        self.history = {
            "train_loss": [], "val_loss": [],
            "train_iou": [], "val_iou": []
        }
    
    def train_epoch(self, dataloader: DataLoader) -> Tuple[float, float]:
        self.model.train()
        total_loss = 0
        total_iou = 0
        
        pbar = tqdm(dataloader, desc="Training")
        for batch in pbar:
            images = batch["image"].to(self.device)
            masks = batch["mask"].to(self.device)
            
            self.optimizer.zero_grad()
            
            outputs = self.model(images)
            loss = self.criterion(outputs, masks)
            
            loss.backward()
            self.optimizer.step()
            
            total_loss += loss.item()
            total_iou += iou_score(outputs, masks)
            
            pbar.set_postfix({
                "loss": f"{loss.item():.4f}",
                "iou": f"{iou_score(outputs, masks):.4f}"
            })
        
        return total_loss / len(dataloader), total_iou / len(dataloader)
    
    @torch.no_grad()
    def validate(self, dataloader: DataLoader) -> Tuple[float, float]:
        self.model.eval()
        total_loss = 0
        total_iou = 0
        
        for batch in tqdm(dataloader, desc="Validation"):
            images = batch["image"].to(self.device)
            masks = batch["mask"].to(self.device)
            
            outputs = self.model(images)
            loss = self.criterion(outputs, masks)
            
            total_loss += loss.item()
            total_iou += iou_score(outputs, masks)
        
        return total_loss / len(dataloader), total_iou / len(dataloader)
    
    def fit(self, train_loader: DataLoader, val_loader: DataLoader, epochs: int):
        best_val_iou = 0
        
        for epoch in range(epochs):
            print(f"\nEpoch {epoch+1}/{epochs}")
            
            train_loss, train_iou = self.train_epoch(train_loader)
            val_loss, val_iou = self.validate(val_loader)
            
            self.scheduler.step(val_loss)
            
            self.history["train_loss"].append(train_loss)
            self.history["val_loss"].append(val_loss)
            self.history["train_iou"].append(train_iou)
            self.history["val_iou"].append(val_iou)
            
            print(f"Train Loss: {train_loss:.4f} | Train IoU: {train_iou:.4f}")
            print(f"Val Loss: {val_loss:.4f} | Val IoU: {val_iou:.4f}")
            
            # Salvar melhor modelo
            if val_iou > best_val_iou:
                best_val_iou = val_iou
                torch.save({
                    "epoch": epoch,
                    "model_state_dict": self.model.state_dict(),
                    "optimizer_state_dict": self.optimizer.state_dict(),
                    "val_iou": val_iou,
                }, "b_est_model.pth")
                print(f"✓ Modelo salvo (IoU: {val_iou:.4f})")
        
        return self.history


# =============================================================================
# ESTIMATIVA DE CONSUMO
# =============================================================================

class ConsumptionEstimator:
    """
    Estima o consumo nutricional comparando imagens pré e pós-refeição.
    """
    
    def __init__(self, model_path: str, device: str = "cpu"):
        self.device = device
        self.model = UNet(in_channels=3, out_channels=1)
        
        checkpoint = torch.load(model_path, map_location=device)
        self.model.load_state_dict(checkpoint["model_state_dict"])
        self.model.to(device)
        self.model.eval()
        
        self.transform = get_transforms(mode="val")
        
        # Tabela nutricional por classe (exemplo - expandir com dados reais)
        self.nutrition_table = {
            "arroz": {"kcal_100g": 130, "protein_100g": 2.7, "carbs_100g": 28, "fat_100g": 0.3},
            "feijao": {"kcal_100g": 76, "protein_100g": 4.8, "carbs_100g": 13.6, "fat_100g": 0.5},
            "carne": {"kcal_100g": 250, "protein_100g": 26, "carbs_100g": 0, "fat_100g": 15},
            "frango": {"kcal_100g": 165, "protein_100g": 31, "carbs_100g": 0, "fat_100g": 3.6},
            "salada": {"kcal_100g": 15, "protein_100g": 1.2, "carbs_100g": 2.9, "fat_100g": 0.2},
            "default": {"kcal_100g": 100, "protein_100g": 5, "carbs_100g": 15, "fat_100g": 3}
        }
    
    def preprocess_image(self, image_path: str) -> torch.Tensor:
        """Preprocessa imagem para inferência"""
        image = cv2.imread(image_path)
        image = cv2.cvtColor(image, cv2.COLOR_BGR2RGB)
        
        transformed = self.transform(image=image)
        return transformed["image"].unsqueeze(0).to(self.device)
    
    @torch.no_grad()
    def segment_food(self, image_path: str) -> np.ndarray:
        """Retorna máscara de segmentação para a imagem"""
        image_tensor = self.preprocess_image(image_path)
        output = self.model(image_tensor)
        mask = (output > 0.5).float().cpu().numpy().squeeze()
        return mask
    
    def calculate_area(self, mask: np.ndarray) -> float:
        """Calcula área em pixels da máscara"""
        return np.sum(mask)
    
    def estimate_weight(self, mask: np.ndarray, food_class: str = "default") -> float:
        """
        Estima peso em gramas baseado na área segmentada.
        
        NOTA: Esta é uma estimativa simplificada. Para produção, 
        calibrar com dados reais de pesagem.
        """
        area_pixels = self.calculate_area(mask)
        
        # Converter pixels para cm² (assumindo resolução conhecida da câmera)
        # Em produção, usar calibração com objeto de referência
        pixels_per_cm = 50  # CALIBRAR
        area_cm2 = area_pixels / (pixels_per_cm ** 2)
        
        # Aplicar fator de densidade
        density = config.pixel_to_gram_factor.get(
            food_class, 
            config.pixel_to_gram_factor["default"]
        )
        
        weight_grams = area_cm2 * density * 10  # fator de ajuste
        
        return max(0, weight_grams)
    
    def estimate_nutrition(self, weight_grams: float, food_class: str) -> Dict:
        """Calcula valores nutricionais baseado no peso estimado"""
        nutrition = self.nutrition_table.get(
            food_class, 
            self.nutrition_table["default"]
        )
        
        factor = weight_grams / 100
        
        return {
            "peso_g": round(weight_grams, 1),
            "kcal": round(nutrition["kcal_100g"] * factor, 1),
            "proteina_g": round(nutrition["protein_100g"] * factor, 1),
            "carboidratos_g": round(nutrition["carbs_100g"] * factor, 1),
            "gorduras_g": round(nutrition["fat_100g"] * factor, 1)
        }
    
    def compare_meals(
        self, 
        pre_image: str, 
        post_image: str,
        food_class: str = "default"
    ) -> Dict:
        """
        Compara imagens pré e pós-refeição para estimar consumo.
        
        Returns:
            Dict com métricas de consumo
        """
        # Segmentar ambas as imagens
        mask_pre = self.segment_food(pre_image)
        mask_post = self.segment_food(post_image)
        
        # Calcular áreas
        area_pre = self.calculate_area(mask_pre)
        area_post = self.calculate_area(mask_post)
        
        # Estimar pesos
        weight_pre = self.estimate_weight(mask_pre, food_class)
        weight_post = self.estimate_weight(mask_post, food_class)
        
        # Calcular consumo
        weight_consumed = weight_pre - weight_post
        consumption_rate = (weight_consumed / weight_pre * 100) if weight_pre > 0 else 0
        
        # Estimar nutrientes consumidos
        nutrition = self.estimate_nutrition(weight_consumed, food_class)
        
        return {
            "food_class": food_class,
            "peso_inicial_g": round(weight_pre, 1),
            "peso_final_g": round(weight_post, 1),
            "peso_consumido_g": round(weight_consumed, 1),
            "taxa_consumo_pct": round(consumption_rate, 1),
            "nutrientes_consumidos": nutrition,
            "mascaras": {
                "pre": mask_pre,
                "post": mask_post
            }
        }


# =============================================================================
# API PARA INTEGRAÇÃO COM BACKEND
# =============================================================================

class NutritionalMonitoringAPI:
    """
    API simplificada para integração com o backend do sistema hospitalar.
    """
    
    def __init__(self, model_path: str):
        self.estimator = ConsumptionEstimator(model_path)
        self.results_db = []  # Em produção, usar banco real
    
    def process_meal(
        self,
        patient_id: str,
        meal_id: str,
        pre_image_path: str,
        post_image_path: str,
        food_items: List[str]
    ) -> Dict:
        """
        Processa uma refeição completa e retorna análise nutricional.
        """
        results = {
            "patient_id": patient_id,
            "meal_id": meal_id,
            "timestamp": pd.Timestamp.now().isoformat(),
            "items": [],
            "totais": {
                "kcal": 0,
                "proteina_g": 0,
                "carboidratos_g": 0,
                "gorduras_g": 0
            }
        }
        
        for food_class in food_items:
            try:
                analysis = self.estimator.compare_meals(
                    pre_image_path,
                    post_image_path,
                    food_class
                )
                
                results["items"].append(analysis)
                
                # Acumular totais
                nut = analysis["nutrientes_consumidos"]
                results["totais"]["kcal"] += nut["kcal"]
                results["totais"]["proteina_g"] += nut["proteina_g"]
                results["totais"]["carboidratos_g"] += nut["carboidratos_g"]
                results["totais"]["gorduras_g"] += nut["gorduras_g"]
                
            except Exception as e:
                results["items"].append({
                    "food_class": food_class,
                    "error": str(e)
                })
        
        # Arredondar totais
        for key in results["totais"]:
            results["totais"][key] = round(results["totais"][key], 1)
        
        # Salvar resultado
        self.results_db.append(results)
        
        return results
    
    def get_patient_history(self, patient_id: str) -> List[Dict]:
        """Retorna histórico de refeições de um paciente"""
        return [r for r in self.results_db if r["patient_id"] == patient_id]
    
    def export_to_powerbi(self, output_path: str):
        """Exporta dados em formato para Power BI"""
        records = []
        
        for result in self.results_db:
            for item in result["items"]:
                if "error" not in item:
                    records.append({
                        "patient_id": result["patient_id"],
                        "meal_id": result["meal_id"],
                        "timestamp": result["timestamp"],
                        "food_class": item["food_class"],
                        "peso_consumido_g": item["peso_consumido_g"],
                        "taxa_consumo_pct": item["taxa_consumo_pct"],
                        "kcal": item["nutrientes_consumidos"]["kcal"],
                        "proteina_g": item["nutrientes_consumidos"]["proteina_g"],
                        "carboidratos_g": item["nutrientes_consumidos"]["carboidratos_g"],
                        "gorduras_g": item["nutrientes_consumidos"]["gorduras_g"]
                    })
        
        df = pd.DataFrame(records)
        df.to_csv(output_path, index=False)
        print(f"Dados exportados para: {output_path}")
        return df


# =============================================================================
# EXEMPLO DE USO
# =============================================================================

def main():
    """Demonstração do pipeline completo"""
    
    print("=" * 60)
    print("SISTEMA DE MONITORAMENTO NUTRICIONAL HOSPITALAR")
    print("Pipeline de IA - Visão Computacional")
    print("=" * 60)
    
    # 1. Preparar dados (quando dataset estiver disponível)
    print("\n[1] Configurando dataset...")
    
    # Para demonstração, criar dados sintéticos
    # Em produção, usar: dataset = BrazilianFoodDataset(config.data_root)
    
    # 2. Inicializar modelo
    print("\n[2] Inicializando modelo U-Net...")
    model = UNet(in_channels=3, out_channels=1)
    print(f"    Parâmetros: {sum(p.numel() for p in model.parameters()):,}")
    
    # 3. Exemplo de inferência (com modelo treinado)
    print("\n[3] Exemplo de uso do sistema completo:")
    print("""
    # Quando tiver o modelo treinado:
    
    api = NutritionalMonitoringAPI("best_model.pth")
    
    resultado = api.process_meal(
        patient_id="PAC001",
        meal_id="ALMOCO_2024_01_15",
        pre_image_path="/capturas/bandeja_pre_001.jpg",
        post_image_path="/capturas/bandeja_pos_001.jpg",
        food_items=["arroz", "feijao", "frango", "salada"]
    )
    
    print(f"Consumo total: {resultado['totais']['kcal']} kcal")
    print(f"Taxa de consumo: {resultado['items'][0]['taxa_consumo_pct']}%")
    
    # Exportar para Power BI
    api.export_to_powerbi("dados_nutricionais.csv")
    """)
    
    print("\n[4] Próximos passos para o TCC:")
    print("    1. Baixar e organizar o dataset Brazilian Food Images")
    print("    2. Executar treinamento do U-Net")
    print("    3. Calibrar conversão pixel→grama com balança de precisão")
    print("    4. Integrar com API do backend")
    print("    5. Validar com nutricionistas do hospital")


if __name__ == "__main__":
    main()