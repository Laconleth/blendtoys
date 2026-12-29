# Merge Düzeltici

Blender'da **Merge by Distance** sonrası bozulan gölgelendirmeyi tek tuşla düzelten eklenti.

*A one-click Blender add-on that merges vertices safely and fixes the shading that usually breaks afterwards. The interface is in Turkish.*

![Orijinal, normal merge ve eklentiyle](gorseller/once-sonra.png)

## Ne yapar?

- Üst üste duran vertexleri birleştirir, detaylar çökmesin diye mesafeyi gerekirse kendisi düşürür
- Normalleri düzeltir, içe aktarılan modellerden kalan eski normal verisini temizler
- Üst üste binmiş çift yüzleri siler
- Hangi kenarın keskin olduğunu modelin orijinal gölgelendirmesinden okur, bevel'leri ve boruları bozmaz

## Kurulum

1. Sağ üstteki **Releases** bölümünden zip'i indir, açma
2. Blender'da **Edit > Preferences > Add-ons** bölümüne gir
3. Sağ üstteki oktan **Install from Disk** de ve zip'i seç
4. **Merge Düzeltici by @laconleth** tikli değilse tikle

Blender 4.1 ve üstü için yazıldı, 5.0 ve 5.3.1'de denendi.

## Kullanım

![Panel](gorseller/panel.png)

1. Objeyi seç. Önceden merge yapma, onu eklenti yapıyor
2. `N` tuşuna bas, **Düzeltici** sekmesini aç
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

## Bilinen sınırlar

- Edit Mode'da bile objenin tamamına uygulanır
- İç içe geçen parçaları tek gövde yapmaz, onun için Boolean kullan
- Önceki bir merge'de çökmüş detayı geri getiremez

## Lisans

[GPL-3.0-or-later](LICENSE) © 2026 [Laconleth](https://github.com/Laconleth)
