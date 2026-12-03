terraform {
  required_version = ">= 1.8.0, < 2.0.0"

  required_providers {
    docker = {
      source  = "kreuzwerker/docker"
      version = "= 3.6.2"
    }
  }
}

module "label" {
  source  = "cloudposse/label/null"
  version = "0.25.0"
  name    = "statusdienst"
  stage   = "test"
}

resource "docker_network" "test" {
  name = module.label.id
}
