// The 18 real products of backend/app/testing/fixtures/products.json (DummyJSON data, with tags),
// copied as-is. Used only by the MSW mock handlers and the test factories.
import type { ProductCard } from '../api/client.ts';

export const mockProducts: ProductCard[] = [
  {
    "id": 101,
    "title": "Apple AirPods Max Silver",
    "description": "The Apple AirPods Max in Silver are premium over-ear headphones with high-fidelity audio, adaptive EQ, and active noise cancellation. Experience immersive sound in style.",
    "price": 549.99,
    "thumbnail": "https://cdn.dummyjson.com/product-images/mobile-accessories/apple-airpods-max-silver/thumbnail.webp",
    "category": "mobile-accessories",
    "brand": "Apple",
    "rating": 3.47,
    "tags": [
      "electronics",
      "over-ear headphones"
    ]
  },
  {
    "id": 100,
    "title": "Apple Airpods",
    "description": "The Apple Airpods offer a seamless wireless audio experience. With easy pairing, high-quality sound, and Siri integration, they are perfect for on-the-go listening.",
    "price": 129.99,
    "thumbnail": "https://cdn.dummyjson.com/product-images/mobile-accessories/apple-airpods/thumbnail.webp",
    "category": "mobile-accessories",
    "brand": "Apple",
    "rating": 4.15,
    "tags": [
      "electronics",
      "wireless earphones"
    ]
  },
  {
    "id": 107,
    "title": "Beats Flex Wireless Earphones",
    "description": "The Beats Flex Wireless Earphones offer a comfortable and versatile audio experience. With magnetic earbuds and up to 12 hours of battery life, they are ideal for everyday use.",
    "price": 49.99,
    "thumbnail": "https://cdn.dummyjson.com/product-images/mobile-accessories/beats-flex-wireless-earphones/thumbnail.webp",
    "category": "mobile-accessories",
    "brand": "Beats",
    "rating": 4.24,
    "tags": [
      "electronics",
      "wireless earphones"
    ]
  },
  {
    "id": 104,
    "title": "Apple iPhone Charger",
    "description": "The Apple iPhone Charger is a high-quality charger designed for fast and efficient charging of your iPhone. Ensure your device stays powered up and ready to go.",
    "price": 19.99,
    "thumbnail": "https://cdn.dummyjson.com/product-images/mobile-accessories/apple-iphone-charger/thumbnail.webp",
    "category": "mobile-accessories",
    "brand": "Apple",
    "rating": 4.15,
    "tags": [
      "electronics",
      "chargers"
    ]
  },
  {
    "id": 111,
    "title": "Selfie Stick Monopod",
    "description": "The Selfie Stick Monopod is a extendable and foldable device for capturing the perfect selfie or group photo. Compatible with smartphones and cameras.",
    "price": 12.99,
    "thumbnail": "https://cdn.dummyjson.com/product-images/mobile-accessories/selfie-stick-monopod/thumbnail.webp",
    "category": "mobile-accessories",
    "brand": "SnapTech",
    "rating": null,
    "tags": [
      "electronics",
      "selfie accessories"
    ]
  },
  {
    "id": 78,
    "title": "Apple MacBook Pro 14 Inch Space Grey",
    "description": "The MacBook Pro 14 Inch in Space Grey is a powerful and sleek laptop, featuring Apple's M1 Pro chip for exceptional performance and a stunning Retina display.",
    "price": 1999.99,
    "thumbnail": "https://cdn.dummyjson.com/product-images/laptops/apple-macbook-pro-14-inch-space-grey/thumbnail.webp",
    "category": "laptops",
    "brand": "Apple",
    "rating": 3.65,
    "tags": [
      "laptops",
      "apple"
    ]
  },
  {
    "id": 80,
    "title": "Huawei Matebook X Pro",
    "description": "The Huawei Matebook X Pro is a slim and stylish laptop with a high-resolution touchscreen display, offering a premium experience for users on the go.",
    "price": 1399.99,
    "thumbnail": "https://cdn.dummyjson.com/product-images/laptops/huawei-matebook-x-pro/thumbnail.webp",
    "category": "laptops",
    "brand": "Huawei",
    "rating": 4.98,
    "tags": [
      "laptops"
    ]
  },
  {
    "id": 81,
    "title": "Lenovo Yoga 920",
    "description": "The Lenovo Yoga 920 is a 2-in-1 convertible laptop with a flexible hinge, allowing you to use it as a laptop or tablet, offering versatility and portability.",
    "price": 1099.99,
    "thumbnail": "https://cdn.dummyjson.com/product-images/laptops/lenovo-yoga-920/thumbnail.webp",
    "category": "laptops",
    "brand": "Lenovo",
    "rating": 2.86,
    "tags": [
      "laptops"
    ]
  },
  {
    "id": 123,
    "title": "iPhone 13 Pro",
    "description": "The iPhone 13 Pro is a cutting-edge smartphone with a powerful camera system, high-performance chip, and stunning display. It offers advanced features for users who demand top-notch technology.",
    "price": 1099.99,
    "thumbnail": "https://cdn.dummyjson.com/product-images/smartphones/iphone-13-pro/thumbnail.webp",
    "category": "smartphones",
    "brand": "Apple",
    "rating": 4.12,
    "tags": [
      "smartphones",
      "apple"
    ]
  },
  {
    "id": 128,
    "title": "Realme C35",
    "description": "The Realme C35 is a budget-friendly smartphone with a focus on providing essential features for everyday use. It offers a reliable performance and user-friendly experience.",
    "price": 149.99,
    "thumbnail": "https://cdn.dummyjson.com/product-images/smartphones/realme-c35/thumbnail.webp",
    "category": "smartphones",
    "brand": "Realme",
    "rating": 4.2,
    "tags": [
      "smartphones",
      "realme"
    ]
  },
  {
    "id": 132,
    "title": "Samsung Galaxy S8",
    "description": "The Samsung Galaxy S8 is a premium smartphone with an Infinity Display, offering a stunning visual experience. It boasts advanced camera capabilities and cutting-edge technology.",
    "price": 499.99,
    "thumbnail": "https://cdn.dummyjson.com/product-images/smartphones/samsung-galaxy-s8/thumbnail.webp",
    "category": "smartphones",
    "brand": "Samsung",
    "rating": 4.4,
    "tags": [
      "smartphones",
      "samsung galaxy"
    ]
  },
  {
    "id": 88,
    "title": "Nike Air Jordan 1 Red And Black",
    "description": "The Nike Air Jordan 1 in Red and Black is an iconic basketball sneaker known for its stylish design and high-performance features, making it a favorite among sneaker enthusiasts and athletes.",
    "price": 149.99,
    "thumbnail": "https://cdn.dummyjson.com/product-images/mens-shoes/nike-air-jordan-1-red-and-black/thumbnail.webp",
    "category": "mens-shoes",
    "brand": "Nike",
    "rating": 4.77,
    "tags": [
      "footwear",
      "athletic shoes"
    ]
  },
  {
    "id": 90,
    "title": "Puma Future Rider Trainers",
    "description": "The Puma Future Rider Trainers offer a blend of retro style and modern comfort. Perfect for casual wear, these trainers provide a fashionable and comfortable option for everyday use.",
    "price": 89.99,
    "thumbnail": "https://cdn.dummyjson.com/product-images/mens-shoes/puma-future-rider-trainers/thumbnail.webp",
    "category": "mens-shoes",
    "brand": "Puma",
    "rating": 4.9,
    "tags": [
      "footwear",
      "casual shoes"
    ]
  },
  {
    "id": 16,
    "title": "Apple",
    "description": "Fresh and crisp apples, perfect for snacking or incorporating into various recipes.",
    "price": 1.99,
    "thumbnail": "https://cdn.dummyjson.com/product-images/groceries/apple/thumbnail.webp",
    "category": "groceries",
    "brand": null,
    "rating": 4.19,
    "tags": [
      "fruits"
    ]
  },
  {
    "id": 21,
    "title": "Cucumber",
    "description": "Crisp and hydrating cucumbers, ideal for salads, snacks, or as a refreshing side.",
    "price": 1.49,
    "thumbnail": "https://cdn.dummyjson.com/product-images/groceries/cucumber/thumbnail.webp",
    "category": "groceries",
    "brand": null,
    "rating": 4.07,
    "tags": [
      "vegetables"
    ]
  },
  {
    "id": 30,
    "title": "Kiwi",
    "description": "Nutrient-rich kiwi, perfect for snacking or adding a tropical twist to your dishes.",
    "price": 2.49,
    "thumbnail": "https://cdn.dummyjson.com/product-images/groceries/kiwi/thumbnail.webp",
    "category": "groceries",
    "brand": null,
    "rating": 4.93,
    "tags": [
      "fruits"
    ]
  },
  {
    "id": 42,
    "title": "Water",
    "description": "Pure and refreshing bottled water, essential for staying hydrated throughout the day.",
    "price": 0.99,
    "thumbnail": "https://cdn.dummyjson.com/product-images/groceries/water/thumbnail.webp",
    "category": "groceries",
    "brand": null,
    "rating": 4.96,
    "tags": [
      "beverages"
    ]
  },
  {
    "id": 17,
    "title": "Beef Steak",
    "description": "High-quality beef steak, great for grilling or cooking to your preferred level of doneness.",
    "price": 12.99,
    "thumbnail": "https://cdn.dummyjson.com/product-images/groceries/beef-steak/thumbnail.webp",
    "category": "groceries",
    "brand": null,
    "rating": 4.47,
    "tags": [
      "meat"
    ]
  }
];
