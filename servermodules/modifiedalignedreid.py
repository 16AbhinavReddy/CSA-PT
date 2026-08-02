# modifiedalignedreid.py

import os
import torch
import torch.nn as nn
from torchvision import transforms
from PIL import Image
from .util.FeatureExtractor import FeatureExtractor
# import models
from .models import init_model

class Aligned_Reid_class:
    def __init__(self):
        os.environ['CUDA_VISIBLE_DEVICES'] = "0"
        self.use_gpu = torch.cuda.is_available()
        self.device = torch.device("cuda" if self.use_gpu else "cpu")
        
        # Set map_location for loading checkpoint
        if self.use_gpu:
            self.map_location = lambda storage, loc: storage.cuda()
        else:
            self.map_location = 'cpu'

        # Initialize the model
        self.model = init_model(
            name='resnet50',
            num_classes=751,
            loss={'softmax', 'metric'},
            use_gpu=self.use_gpu,
            aligned=True
        )
        
        # Load the checkpoint
        self.checkpoint = torch.load(
            "./log/checkpoint_ep300.pth",
            map_location=self.map_location,
            encoding='latin1'
        )
        self.model.load_state_dict(self.checkpoint['state_dict'])  # loads model parameters
        
        # Define which layers to extract
        self.extracted_layers = ['7']  # Adjust as per your model architecture
        
        # Initialize Feature Extractor
        self.myexactor = FeatureExtractor(self.model, self.extracted_layers)
        
        # Define image transformations
        self.img_transform = transforms.Compose([
            transforms.Resize((256, 128)),
            transforms.ToTensor(),
            transforms.Normalize(
                mean=[0.485, 0.456, 0.406], 
                std=[0.229, 0.224, 0.225]
            ),
        ])
        
        self.model.eval()
        if self.use_gpu:
            self.model = self.model.to(self.device)
            self.myexactor = self.myexactor.to(self.device)
        
        # Initialize pooling layers once
        self.maxpool = nn.MaxPool2d(kernel_size=(1, 4)).to(self.device)  # Adjust kernel_size as needed
        self.avgpool = nn.AvgPool2d(kernel_size=(1, 4)).to(self.device)  # Adjust kernel_size as needed

    def torch_normalizer(self, tensor):
        """Normalize a tensor along dimension 2."""
        return tensor / tensor.norm(dim=2, keepdim=True)

    def pool2d(self, tensor, pool_type='max'):
        """
        Applies 2D pooling (max or mean) to the input tensor.
        
        Args:
            tensor (torch.Tensor): Input tensor of shape (batch_size, channels, height, width).
            pool_type (str): Type of pooling to apply ('max' or 'mean').
        
        Returns:
            torch.Tensor: Pooled tensor of shape (batch_size, height, channels).
        """
        _, _, height, width = tensor.size()
        kernel_size = (max(height // 8, 1), width)

        if self.maxpool.kernel_size != kernel_size:
            self.maxpool = nn.MaxPool2d(kernel_size=kernel_size).to(self.device)
        if self.avgpool.kernel_size != kernel_size:
            self.avgpool = nn.AvgPool2d(kernel_size=kernel_size).to(self.device)

        if pool_type == 'max':
            pooled = self.maxpool(tensor)  # Shape: (batch_size, channels, height, 1)
        elif pool_type == 'mean':
            pooled = self.avgpool(tensor)  # Shape: (batch_size, channels, height, 1)
        else:
            raise ValueError(f"Unsupported pooling type: {pool_type}")

        # Remove the last dimension and permute to (batch_size, height, channels)
        pooled = pooled.squeeze(-1).permute(0, 2, 1)  # Shape: (batch_size, height, channels)
        
        return pooled  # Returning tensor instead of list

    def inference(self, images):
        """
        Perform inference on a batch of person images.
        
        Args:
            images (List[PIL.Image]): List of person images.
        
        Returns:
            torch.Tensor: Pooled features for the batch.
        """
        # Batch transform images
        transformed_imgs = [self.img_transform(img) for img in images]
        batch_tensor = torch.stack(transformed_imgs).to(self.device)  # Shape: (batch_size, channels, height, width)
        
        # Extract features
        with torch.no_grad():
            features = self.myexactor(batch_tensor)[0]  # Extracted layers are returned as a list
            pooled_features = self.pool2d(features, pool_type='max')  # Shape: (batch_size, height, channels)
            normalized_feats = self.torch_normalizer(pooled_features)  # Normalize in a batched manner
        
        return normalized_feats  # Returning tensor

    def inference2(self, images):
        """
        Perform inference on a batch of images for initiation.
        
        Args:
            images (List[PIL.Image]): List of images.
        
        Returns:
            List[torch.Tensor]: List of feature tensors.
        """
        # Reuse the inference method
        features = self.inference(images)
        return [feat for feat in features]  # Convert tensor to list of tensors
