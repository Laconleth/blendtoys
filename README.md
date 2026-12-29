# BlendToys

Blender için modelleme araçları. Şu an iki araç var:

- **Merge Tool:** Merge by Distance sonrası bozulan gölgelendirmeyi tek tuşla düzeltir
- **Selection Tool:** Seçtiğin parçanın benzerlerini bulup seçer

*Modelling tools for Blender: merge vertices without breaking the shading, and select similar parts in one click. The interface is mostly in Turkish.*

![Panel](gorseller/panel.png)

## Kurulum

1. Sağ üstteki **Releases** bölümünden zip'i indir, açma
2. Blender'da **Edit > Preferences > Add-ons** bölümüne gir
3. Sağ üstteki oktan **Install from Disk** de ve zip'i seç
4. **BlendToys by @laconleth** tikli değilse tikle

1.x sürümü kuruluysa önce onu aynı yerden kaldır.

Blender 4.1 ve üstü için yazıldı, 5.0'da denendi.

## Merge Tool

![Orijinal, normal merge ve eklentiyle](gorseller/once-sonra.png)

- Üst üste duran vertexleri birleştirir, detaylar çökmesin diye mesafeyi gerekirse kendisi düşürür
- Normalleri düzeltir, içe aktarılan modellerden kalan eski normal verisini temizler
- Üst üste binmiş çift yüzleri siler
- Hangi kenarın keskin olduğunu modelin orijinal gölgelendirmesinden okur, bevel'leri ve boruları bozmaz

1. Objeyi seç. Önceden merge yapma, onu eklenti yapıyor
2. `N` tuşuna bas, **BlendToys** sekmesini aç
3. **Birleştir ve Düzelt**'e tıkla
4. Gerekirse sol altta açılan kutudan ayarları değiştir

| Ayar | Ne işe yarar? |
|---|---|
| Mesafe | Bundan yakın vertexler birleşir |
| Detayı koru | Mesafe modele göre fazlaysa düşürür |
| Keskinliği orijinalden al | Keskin kenarları açıyla tahmin etmek yerine modelin orijinal gölgelendirmesinden okur |
| Keskinlik açısı | Yalnızca orijinalden bilgi alınamayan yerde kullanılır: düz gölgeli ya da önceden merge atılıp bozulmuş modeller |
| Eski normal verisini sil | Kapatırsan orijinal gölgelendirme birebir korunur ama modeli sonradan düzenlemek zorlaşır |
| Çift yüzleri sil | Kumaş ve saç gibi bilerek çift yüzlü modellerde kapat |
| İç duvarları da sil | Üst üste konmuş parçaların arasında kalan yüzü siler |

## Selection Tool

![Similar Selection](gorseller/selection.png)

1. Edit Mode'da parçanın tek bir yüzünü seç
2. Panelden **Similar Selection**'a bas ya da **Shift + G** menüsünün en altından seç
3. Gerekirse sol altta açılan kutudan ayarları değiştir

| Ayar | Ne işe yarar? |
|---|---|
| Area | Açıkken yalnızca aynı şekil ve boydaki parçaları, kapalıyken boyu farklı olsa da aynı yapıdaki her parçayı seçer |
| Tolerans | Parçaların ölçüsü en fazla bu kadar farklı olabilir. Düşürürsen kalınlığı az farklı olanları da ayırır |
| UV adasına göre | Bağlı parçalar yerine UV adalarını karşılaştırır |

## Bilinen sınırlar

**Merge Tool**
- Edit Mode'da bile objenin tamamına uygulanır
- İç içe geçen parçaları tek gövde yapmaz, onun için Boolean kullan
- Önceki bir merge'de çökmüş detayı geri getiremez

**Selection Tool**
- Merge atılmamış modelde bir parça kopuk yüzlerden oluşabilir ve eksik seçilir, önce Merge Tool'u kullan

## Lisans

[GPL-3.0-or-later](LICENSE) © 2026 [Laconleth](https://github.com/Laconleth)
